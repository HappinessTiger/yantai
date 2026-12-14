"""Local cover lifecycle tests; all pictures are generated in memory by Pillow."""
import asyncio
from io import BytesIO
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from app.main import create_app
from test_memory import confirmed_book, memory_chapter, memory_document, save_memory
from test_planning import plan_state
from test_workflow import FakeModel, chapter, generate, work


def picture(size=(128, 192), color='red', format='PNG', mode='RGB', **kwargs):
    output = BytesIO()
    with Image.new(mode, size, color) as image:
        image.save(output, format=format, **kwargs)
    return output.getvalue()


class FakeImage:
    def __init__(self):
        self.calls, self.settings = [], []
        self.responses = [picture()]
        self.block = False
        self.ignore_cancel = False
        self.started, self.release = threading.Event(), threading.Event()

    def __call__(self, settings):
        self.settings.append(dict(settings))
        return self

    async def generate(self, prompt):
        self.calls.append(prompt)
        result = self.responses.pop(0)
        if self.block:
            self.started.set()
            try:
                while not self.release.is_set():
                    await asyncio.sleep(.01)
            except asyncio.CancelledError:
                if not self.ignore_cancel:
                    raise
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def cover_client(tmp_path, monkeypatch):
    monkeypatch.setenv('FICTION_DATA_DIR', str(tmp_path / 'isolated'))
    fake_image, fake_text = FakeImage(), FakeModel()
    app = create_app(provider_factory=fake_text, image_provider_factory=fake_image)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        assert client.put('/api/settings', json={'base_url': 'https://text.invalid/v1', 'model': 'fake-text', 'api_key': 'text-private-secret'}).status_code == 200
        assert client.put('/api/cover-settings', json={'base_url': 'https://images.invalid/v1', 'model': 'fake-image', 'api_key': 'image-private-secret'}).status_code == 200
        yield client, fake_image, fake_text, app


def cover_state(client, book):
    response = client.get('/api/works/' + book['id'] + '/cover')
    assert response.status_code == 200, response.text
    return response.json()


def upload(client, book, data, version=0, mime='image/png'):
    return client.put('/api/works/' + book['id'] + '/cover', params={'expected_version': version}, content=data, headers={'content-type': mime})


def start_cover(client, book, version=0, instruction='雨夜江湖，水墨留白。'):
    response = client.post('/api/cover-jobs', json={'work_id': book['id'], 'expected_version': version, 'instruction': instruction})
    assert response.status_code == 200, response.text
    return response.json()


def wait_cover(client, identity):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get('/api/cover-jobs/' + identity)
        assert response.status_code == 200, response.text
        result = response.json()
        if result['status'] not in ('queued', 'running'):
            return result
        time.sleep(.01)
    pytest.fail('Fake image task did not terminate')


def asset_count(app):
    with app.state.db.connection() as conn:
        return conn.execute('SELECT COUNT(*) FROM cover_assets').fetchone()[0]


def apply_cover(client, job, version):
    return client.post('/api/cover-jobs/' + job['id'] + '/apply', json={'expected_version': version})


def test_old_work_defaults_and_upload_normalizes_resizes_strips_metadata_without_touching_prose(cover_client):
    client, fake_image, fake_text, app = cover_client
    text = '作者确认的正文，封面改变不应改写它。'
    book = confirmed_book(client, text)
    save_memory(client, memory_chapter(client, book), memory_document('正文记忆', text))
    initial = cover_state(client, book)
    assert initial['version'] == 0 and initial['cover'] is None and initial['job'] is None
    assert book['cover_version'] == 0 and book['cover'] is None
    before_chapter, before_memory, before_plan = chapter(client, book), memory_chapter(client, book), plan_state(client, book)
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text('Comment', 'PRIVATE_SOURCE_METADATA')
    response = upload(client, book, picture((1600, 2400), pnginfo=metadata))
    assert response.status_code == 200, response.text
    state = response.json()
    asset = state['cover']
    assert state['version'] == 1 and asset['source'] == 'upload'
    assert (asset['width'], asset['height']) == (1200, 1800)
    downloaded = client.get(asset['url'])
    assert downloaded.status_code == 200 and downloaded.headers['content-type'].startswith('image/jpeg')
    assert downloaded.headers['x-content-type-options'] == 'nosniff'
    assert 'private' in downloaded.headers['cache-control']
    assert int(downloaded.headers['content-length']) == len(downloaded.content) <= 5 * 1024 * 1024
    assert b'PRIVATE_SOURCE_METADATA' not in downloaded.content
    with Image.open(BytesIO(downloaded.content)) as decoded:
        assert decoded.format == 'JPEG' and decoded.mode == 'RGB' and decoded.size == (1200, 1800)
    assert chapter(client, book) == before_chapter
    assert memory_chapter(client, book) == before_memory
    assert plan_state(client, book) == before_plan
    restored = client.get('/api/works/' + book['id']).json()
    assert restored['cover_version'] == 1 and restored['cover'] == asset
    app.state.db.initialize()
    assert cover_state(client, book)['cover'] == asset
    assert fake_image.calls == [] and fake_text.calls == []


def test_upload_applies_exif_orientation_and_flattens_transparency_on_white(cover_client):
    client, _images, _text, _app = cover_client
    book = work(client)
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = 'PRIVATE_EXIF_AUTHOR'
    first = upload(client, book, picture((96, 192), format='JPEG', exif=exif), mime='image/jpeg')
    assert first.status_code == 200, first.text
    assert (first.json()['cover']['width'], first.json()['cover']['height']) == (192, 96)
    raw = client.get(first.json()['cover']['url']).content
    with Image.open(BytesIO(raw)) as decoded:
        assert not decoded.getexif()
    assert b'PRIVATE_EXIF_AUTHOR' not in raw
    transparent = picture((128, 192), (150, 20, 20, 0), mode='RGBA')
    second = upload(client, book, transparent, version=1)
    assert second.status_code == 200, second.text
    with Image.open(BytesIO(client.get(second.json()['cover']['url']).content)) as decoded:
        assert min(decoded.getpixel((64, 96))) >= 245


@pytest.mark.parametrize('format,mime', [('PNG', 'image/png'), ('JPEG', 'image/jpeg'), ('WEBP', 'image/webp')])
def test_each_supported_static_format_is_reencoded_as_jpeg(cover_client, format, mime):
    client, _images, _text, _app = cover_client
    response = upload(client, work(client), picture(format=format), mime=mime)
    assert response.status_code == 200, response.text
    downloaded = client.get(response.json()['cover']['url'])
    with Image.open(BytesIO(downloaded.content)) as decoded:
        assert decoded.format == 'JPEG'


@pytest.mark.parametrize('invalid', ['empty', 'forged_png', 'broken_png', 'gif', 'animated_png', 'tiny', 'wide', 'too_many_pixels', 'too_many_bytes'])
def test_invalid_upload_keeps_current_cover_and_adds_no_asset(cover_client, invalid):
    client, fake_image, _text, app = cover_client
    book = work(client)
    original = upload(client, book, picture()).json()
    if invalid == 'empty':
        data = b''
    elif invalid == 'forged_png':
        data = b'<svg><script>PRIVATE_FORGED_BODY</script></svg>'
    elif invalid == 'broken_png':
        data = picture()[:30]
    elif invalid == 'gif':
        data = picture(format='GIF')
    elif invalid == 'animated_png':
        second_frame = Image.new('RGB', (128, 192), 'blue')
        data = picture(save_all=True, append_images=[second_frame], duration=100, loop=0)
        second_frame.close()
    elif invalid == 'tiny':
        data = picture((63, 192))
    elif invalid == 'wide':
        data = picture((8193, 64))
    elif invalid == 'too_many_pixels':
        data = picture((5000, 4001))
    else:
        initial = picture()
        data = initial + b'x' * (10 * 1024 * 1024 + 1 - len(initial))
    before_assets = asset_count(app)
    response = upload(client, book, data, version=1)
    assert 400 <= response.status_code < 500, response.text
    assert 'PRIVATE_FORGED_BODY' not in response.text
    current = cover_state(client, book)
    assert current['version'] == 1 and current['cover'] == original['cover']
    assert asset_count(app) == before_assets and fake_image.calls == []


def test_upload_delete_cas_and_work_isolation(cover_client):
    client, _images, _text, app = cover_client
    first, second = work(client), work(client)
    cover_a = upload(client, first, picture(color='red')).json()['cover']
    cover_b = upload(client, second, picture(color='blue')).json()['cover']
    assert cover_a['id'] != cover_b['id']
    count = asset_count(app)
    assert upload(client, first, picture(color='green'), version=0).status_code == 409
    assert asset_count(app) == count
    assert client.request('DELETE', '/api/works/' + first['id'] + '/cover', json={'expected_version': 0}).status_code == 409
    removed = client.request('DELETE', '/api/works/' + first['id'] + '/cover', json={'expected_version': 1})
    assert removed.status_code == 200 and removed.json()['version'] == 2 and removed.json()['cover'] is None
    assert client.request('DELETE', '/api/works/' + first['id'] + '/cover', json={'expected_version': 1}).status_code == 409
    assert cover_state(client, second)['cover'] == cover_b
    assert client.get('/api/cover-assets/not-found').status_code == 404
    assert client.get('/api/works/not-found/cover').status_code == 404


def test_image_settings_remain_separate_secret_and_require_new_key_when_origin_changes(cover_client):
    client, images, _text, _app = cover_client
    public = client.get('/api/cover-settings').json()
    assert public['has_api_key'] and 'api_key' not in public
    assert 'image-private-secret' not in json.dumps(public)
    text_settings = client.get('/api/settings').json()
    assert text_settings['base_url'] == 'https://text.invalid/v1'
    denied = client.put('/api/cover-settings', json={'base_url': 'https://different.invalid/v1', 'model': 'new-model', 'api_key': None})
    assert denied.status_code in (400, 409)
    assert 'image-private-secret' not in denied.text
    assert client.get('/api/cover-settings').json()['base_url'] == 'https://images.invalid/v1'
    assert client.put('/api/cover-settings', json={'base_url': 'https://images.invalid/v1', 'model': 'changed-model', 'api_key': None}).status_code == 200
    assert client.get('/api/cover-settings').json()['has_api_key']
    assert client.put('/api/cover-settings', json={'base_url': 'https://different.invalid/v1', 'model': 'new-model', 'api_key': 'new-image-secret'}).status_code == 200
    book = work(client)
    result = wait_cover(client, start_cover(client, book)['id'])
    assert result['status'] == 'completed'
    assert images.settings[-1]['api_key'] == 'new-image-secret'
    assert images.settings[-1]['base_url'] == 'https://different.invalid/v1'
    assert client.put('/api/cover-settings', json={'base_url': 'https://different.invalid/v1', 'model': 'new-model', 'api_key': ''}).status_code == 200
    assert not client.get('/api/cover-settings').json()['has_api_key']
    denied = client.post('/api/cover-jobs', json={'work_id': book['id'], 'expected_version': 0})
    assert denied.status_code == 409 and len(images.calls) == 1
    assert client.get('/api/settings').json() == text_settings


def test_ai_cover_is_only_candidate_until_explicit_apply_and_configuration_never_enters_content(cover_client):
    client, images, _text, _app = cover_client
    book = confirmed_book(client, '正文保持原样。')
    original = chapter(client, book)
    result = wait_cover(client, start_cover(client, book)['id'])
    assert result['status'] == 'completed' and result['asset']['source'] == 'ai'
    assert not result['applied'] and result['can_apply']
    state = cover_state(client, book)
    assert state['version'] == 0 and state['cover'] is None and state['job']['id'] == result['id']
    assert len(images.calls) == 1
    for secret in ('image-private-secret', 'text-private-secret', 'https://images.invalid/v1'):
        assert secret not in images.calls[0]
        assert secret not in json.dumps(result)
        assert secret not in client.get('/api/works/' + book['id'] + '/export').text
    adopted = apply_cover(client, result, 0)
    assert adopted.status_code == 200, adopted.text
    assert adopted.json()['cover']['id'] == result['asset']['id'] and adopted.json()['version'] == 1
    assert chapter(client, book) == original
    assert apply_cover(client, result, 1).status_code == 409
    assert not client.get('/api/cover-jobs/' + result['id']).json()['can_apply']


@pytest.mark.parametrize('change', ['cover', 'outline', 'title', 'genre'])
def test_cover_candidate_cannot_apply_after_frozen_sources_change(cover_client, change):
    client, images, _text, app = cover_client
    book = work(client)
    images.block = True
    job = start_cover(client, book)
    assert images.started.wait(2)
    expected_version = 0
    if change == 'cover':
        assert upload(client, book, picture(color='blue')).status_code == 200
        expected_version = 1
    elif change == 'outline':
        assert client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '作者已经改过的故事纲要', 'expected_hash': book['idea_hash']}).status_code == 200
    else:
        with app.state.db.connection(write=True) as conn:
            if change == 'title':
                conn.execute('UPDATE works SET title=? WHERE id=?', ('新标题', book['id']))
            else:
                conn.execute('UPDATE works SET genre=? WHERE id=?', ('武侠', book['id']))
    images.release.set()
    result = wait_cover(client, job['id'])
    assert result['status'] == 'completed' and result['asset'] and not result['can_apply']
    before = cover_state(client, book)
    assert apply_cover(client, result, expected_version).status_code == 409
    after = cover_state(client, book)
    assert after['version'] == before['version'] and after['cover'] == before['cover']


def test_cancel_discards_late_image_without_storing_asset_or_affecting_current_cover(cover_client):
    client, images, _text, app = cover_client
    book = work(client)
    original = upload(client, book, picture(color='blue')).json()['cover']
    before_assets = asset_count(app)
    images.block, images.ignore_cancel = True, True
    job = start_cover(client, book, version=1)
    assert images.started.wait(2)
    assert apply_cover(client, job, 1).status_code == 409
    duplicate = client.post('/api/cover-jobs', json={'work_id': book['id'], 'expected_version': 1})
    assert duplicate.status_code == 409
    assert client.post('/api/cover-jobs/' + job['id'] + '/cancel').json()['status'] == 'cancelled'
    images.release.set()
    time.sleep(.05)
    result = client.get('/api/cover-jobs/' + job['id']).json()
    assert result['status'] == 'cancelled' and result['asset'] is None and not result['can_apply']
    assert asset_count(app) == before_assets
    assert cover_state(client, book)['cover'] == original
    assert apply_cover(client, result, 1).status_code == 409


def test_cover_generation_and_text_generation_are_independent(cover_client):
    client, images, text_model, _app = cover_client
    book = client.post('/api/works/demo').json()
    text_model.responses, text_model.block = ['正在写正文'], True
    text_job = generate(client, book, 'regenerate', book['chapters'][0]['id'])
    assert text_model.started.wait(2)
    cover_job = wait_cover(client, start_cover(client, book)['id'])
    assert cover_job['status'] == 'completed'
    assert client.get('/api/jobs/' + text_job['id']).json()['status'] == 'running'
    client.post('/api/jobs/' + text_job['id'] + '/cancel')
    text_model.release.set()
    assert len(images.calls) == 1 and len(text_model.calls) == 1


@pytest.mark.parametrize('response', [b'PRIVATE_FAKE_IMAGE_BODY', RuntimeError('PRIVATE_IMAGE_EXCEPTION image-private-secret')])
def test_invalid_or_failed_ai_image_does_not_create_asset_retry_or_expose_error_data(cover_client, response):
    client, images, _text, app = cover_client
    book = work(client)
    images.responses = [response]
    before = asset_count(app)
    result = wait_cover(client, start_cover(client, book)['id'])
    assert result['status'] == 'failed' and result['asset'] is None and not result['can_apply']
    public = json.dumps(result)
    assert 'PRIVATE_' not in public and 'image-private-secret' not in public
    assert asset_count(app) == before and cover_state(client, book)['cover'] is None
    assert apply_cover(client, result, 0).status_code == 409
    assert len(images.calls) == 1


def test_startup_preserves_cover_and_interrupts_incomplete_image_task_without_retry(cover_client):
    client, images, _text, app = cover_client
    book = work(client)
    uploaded = upload(client, book, picture()).json()
    job = wait_cover(client, start_cover(client, book, version=1)['id'])
    with app.state.db.connection(write=True) as conn:
        conn.execute("UPDATE cover_jobs SET status='running',candidate_asset_id=NULL WHERE id=?", (job['id'],))
    app.state.db.initialize()
    app.state.db.initialize()
    state = cover_state(client, book)
    assert state['version'] == 1 and state['cover'] == uploaded['cover']
    assert state['job']['status'] == 'interrupted' and state['job']['asset'] is None
    assert not state['job']['can_apply'] and len(images.calls) == 1
    assert client.get(uploaded['cover']['url']).status_code == 200
