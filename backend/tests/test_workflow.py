import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.database import Database
from app.writing_packs import DEMO_SETUP, writing_pack


class FakeModel:
    """No network. A controllable provider for genuine timing and version boundaries."""
    def __init__(self, responses=None):
        self.responses = list(responses or [json.dumps(DEMO_SETUP, ensure_ascii=False), 'AI_RAW_DRAFT：第一章正文。'])
        self.calls = []
        self.release = threading.Event()
        self.started = threading.Event()
        self.block = False
        self.ignore_cancel = False

    def __call__(self, _settings):
        return self

    async def generate(self, messages, on_text, max_tokens=0):
        self.calls.append(messages)
        text = self.responses.pop(0)
        await on_text(text[:12])
        if self.block:
            self.started.set()
            try:
                while not self.release.is_set():
                    await asyncio.sleep(0.01)
            except asyncio.CancelledError:
                if not self.ignore_cancel:
                    raise
        await on_text(text)
        return text

    async def test(self):
        pass


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv('FICTION_DATA_DIR', str(tmp_path / 'isolated'))
    fake = FakeModel()
    app = create_app(provider_factory=fake)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        client.put('/api/settings', json={'base_url': 'https://provider.invalid/v1', 'model': 'fake', 'api_key': 'private-test-secret'})
        yield client, fake, app


def work(client):
    result = client.post('/api/works', json={'idea': '一个雨夜的故事'})
    assert result.status_code == 200, result.text
    return result.json()


def wait_job(client, identity):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = client.get(f'/api/jobs/{identity}').json()
        if result['status'] not in ('queued', 'running'):
            return result
        time.sleep(0.01)
    pytest.fail('Fake job did not terminate')


def generate(client, book, operation='first', chapter_id=None):
    payload = {'work_id': book['id'], 'operation': operation}
    if chapter_id:
        payload['chapter_id'] = chapter_id
    response = client.post('/api/generations', json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def chapter(client, book, index=0):
    return client.get('/api/works/' + book['id']).json()['chapters'][index]


def test_two_step_author_edit_confirm_then_continue_uses_only_confirmed_text(app_client):
    client, fake, _app = app_client
    book = work(client)
    job = wait_job(client, generate(client, book)['id'])
    assert job['status'] == 'completed' and job['applied']
    assert len(fake.calls) == 2
    ch = chapter(client, book)
    assert ch['has_unconfirmed_changes'] and ch['confirmed_content'] is None
    result = client.patch(f"/api/chapters/{ch['id']}", json={'content': 'AUTHOR_FINAL：林见把信交给警察。', 'expected_version': ch['draft_version']})
    edited = result.json()
    assert result.status_code == 200
    denied = client.post('/api/generations', json={'work_id': book['id'], 'operation': 'next', 'chapter_id': ch['id']})
    assert denied.status_code == 409 and denied.json()['code'] == 'CHAPTER_NOT_CONFIRMED'
    confirmed = client.post(f"/api/chapters/{ch['id']}/confirm", json={'expected_version': edited['draft_version']}).json()
    assert confirmed['draft_version'] == edited['draft_version']
    assert confirmed['confirmed_content'] == edited['content']
    assert not confirmed['has_unconfirmed_changes']
    fake.responses.append('第二章：警察接过那封信。')
    nxt = wait_job(client, generate(client, book, 'next', ch['id'])['id'])
    assert nxt['status'] == 'completed'
    prompt = json.dumps(fake.calls[-1], ensure_ascii=False)
    assert 'AUTHOR_FINAL' in prompt and 'AI_RAW_DRAFT' not in prompt
    assert 'AI暂拟资料' not in prompt
    assert chapter(client, book, 1)['number'] == 2


def test_save_conflict_restore_new_draft_and_confirmation_not_rolled_back(app_client):
    client, _fake, _app = app_client
    book = work(client)
    ch = chapter(client, book)
    saved = client.patch(f"/api/chapters/{ch['id']}", json={'content': '作者第一稿', 'expected_version': 1}).json()
    confirmed = client.post(f"/api/chapters/{ch['id']}/confirm", json={'expected_version': saved['draft_version']}).json()
    conflict = client.patch(f"/api/chapters/{ch['id']}", json={'content': '过时覆盖', 'expected_version': 1})
    assert conflict.status_code == 409
    assert chapter(client, book)['content'] == '作者第一稿'
    revisions = client.get(f"/api/chapters/{ch['id']}/revisions").json()['revisions']
    restored = client.post(f"/api/chapters/{ch['id']}/restore", json={'revision_id': revisions[-1]['id'], 'expected_version': saved['draft_version']}).json()
    assert restored['content'] == '' and restored['draft_version'] > saved['draft_version']
    assert restored['confirmed_revision_id'] == confirmed['confirmed_revision_id']
    assert restored['confirmed_content'] == '作者第一稿' and restored['has_unconfirmed_changes']
    assert len(client.get(f"/api/chapters/{ch['id']}/revisions").json()['revisions']) > len(revisions)


def test_candidate_never_overwrites_edit_made_during_generation(app_client):
    client, fake, _app = app_client
    book = client.post('/api/works/demo').json()
    # Regeneration is always a separate candidate; a newer editor save makes it stale.
    fake.responses = ['新候选正文']
    fake.block = True
    job = generate(client, book, 'regenerate', book['chapters'][0]['id'])
    assert fake.started.wait(2)
    ch = book['chapters'][0]
    saved = client.patch(f"/api/chapters/{ch['id']}", json={'content': '作者正在输入的新稿', 'expected_version': ch['draft_version']}).json()
    fake.release.set()
    result = wait_job(client, job['id'])
    assert not result['applied'] and result['candidate_id']
    candidate = client.get('/api/candidates/' + result['candidate_id']).json()
    assert candidate['content'] == '新候选正文'
    response = client.post('/api/candidates/' + result['candidate_id'] + '/apply', json={'expected_version': saved['draft_version']})
    assert response.status_code == 409
    assert chapter(client, book)['content'] == '作者正在输入的新稿'


def test_regeneration_requires_explicit_apply(app_client):
    client, fake, _app = app_client
    book = client.post('/api/works/demo').json()
    ch = book['chapters'][0]
    fake.responses = ['新候选正文']
    result = wait_job(client, generate(client, book, 'regenerate', ch['id'])['id'])
    assert not result['applied'] and chapter(client, book)['content'] == ch['content']
    applied = client.post('/api/candidates/' + result['candidate_id'] + '/apply', json={'expected_version': ch['draft_version']})
    assert applied.status_code == 200 and applied.json()['content'] == '新候选正文'
    assert applied.json()['has_unconfirmed_changes']


def test_cancel_wins_over_late_provider_and_one_active_job(app_client):
    client, fake, _app = app_client
    book = client.post('/api/works/demo').json()
    fake.responses = ['迟到的完整正文']
    fake.block, fake.ignore_cancel = True, True
    job = generate(client, book, 'regenerate', book['chapters'][0]['id'])
    assert fake.started.wait(2)
    busy = client.post('/api/generations', json={'work_id': book['id'], 'operation': 'regenerate', 'chapter_id': book['chapters'][0]['id']})
    assert busy.status_code == 409
    cancelled = client.post(f"/api/jobs/{job['id']}/cancel").json()
    assert cancelled['status'] == 'cancelled'
    time.sleep(0.05)
    result = client.get(f"/api/jobs/{job['id']}").json()
    assert result['status'] == 'cancelled' and result['candidate_id'] is None
    assert chapter(client, book)['content'] == book['chapters'][0]['content']


def test_source_change_makes_next_candidate_stale(app_client):
    client, fake, _app = app_client
    book = client.post('/api/works/demo').json()
    ch = book['chapters'][0]
    client.post(f"/api/chapters/{ch['id']}/confirm", json={'expected_version': ch['draft_version']})
    fake.responses = ['基于旧前文的下一章']
    fake.block = True
    job = generate(client, book, 'next', ch['id'])
    assert fake.started.wait(2)
    client.patch(f"/api/chapters/{ch['id']}", json={'content': '作者又修改了前文', 'expected_version': ch['draft_version']})
    fake.release.set()
    result = wait_job(client, job['id'])
    assert not result['applied'] and result['candidate_id']
    assert chapter(client, book, 1)['content'] == ''
    applied = client.post('/api/candidates/' + result['candidate_id'] + '/apply', json={'expected_version': 1})
    assert applied.status_code == 409 and applied.json()['code'] == 'CONTEXT_CHANGED'


def test_invalid_setup_fails_without_prose_or_candidate(app_client):
    client, fake, _app = app_client
    fake.responses = ['{"premise": "不完整"}']
    book = work(client)
    result = wait_job(client, generate(client, book)['id'])
    assert result['status'] == 'failed' and result['candidate_id'] is None
    assert len(fake.calls) == 1 and chapter(client, book)['content'] == ''


def test_secret_redaction_model_not_configured_and_demo_no_calls(app_client):
    client, fake, _app = app_client
    public = client.get('/api/settings').json()
    assert public['has_api_key'] and 'api_key' not in public
    assert 'private-test-secret' not in client.get('/api/settings').text
    malformed = client.put('/api/settings', json={'base_url': 'https://provider.invalid/v1', 'model': 'x', 'api_key': {'secret': 'private-test-secret'}})
    assert malformed.status_code == 422 and 'private-test-secret' not in malformed.text
    kept = client.put('/api/settings', json={'base_url': 'https://provider.invalid/v1', 'model': 'x'}).json()
    assert kept['has_api_key']
    client.put('/api/settings', json={'base_url': '', 'model': '', 'api_key': ''})
    book = client.post('/api/works/demo').json()
    assert book['source'] == 'demo' and '示例' in book['title'] and not fake.calls
    response = client.post('/api/generations', json={'work_id': book['id'], 'operation': 'regenerate', 'chapter_id': book['chapters'][0]['id']})
    assert response.status_code == 409 and response.json()['code'] == 'MODEL_NOT_CONFIGURED'
    exported = client.get('/api/works/' + book['id'] + '/export')
    assert '示例，不调用 AI' in exported.text and '包含待审稿' in exported.text


def test_loopback_host_and_cross_origin_mutations_are_blocked(app_client):
    client, _fake, _app = app_client
    assert client.get('/api/health', headers={'Host': 'attacker.invalid'}).status_code == 403
    assert client.post('/api/works/demo', headers={'Origin': 'https://attacker.invalid'}).status_code == 403
    assert client.post('/api/works/demo', headers={'Origin': 'null'}).status_code == 403
    assert client.get('/api/health', headers={'Origin': 'http://localhost:5173'}).status_code == 200


def test_restart_interrupts_unfinished_job_without_model_call(tmp_path):
    db = Database(tmp_path)
    db.initialize()
    book = db.create_work('重启测试')
    job = db.begin_job(book['id'], 'first', None, '', writing_pack('通用'))
    fake = FakeModel()
    with TestClient(create_app(tmp_path, fake), base_url='http://127.0.0.1') as client:
        result = client.get('/api/jobs/' + job['id']).json()
        assert result['status'] == 'interrupted' and result['candidate_id'] is None
        assert not fake.calls


def test_cancelled_next_reuses_empty_chapter_on_retry(app_client):
    client, fake, _app = app_client
    book = client.post('/api/works/demo').json()
    ch = book['chapters'][0]
    client.post(f"/api/chapters/{ch['id']}/confirm", json={'expected_version': ch['draft_version']})
    fake.responses = ['取消的正文', '重试正文']
    fake.block = True
    first = generate(client, book, 'next', ch['id'])
    assert fake.started.wait(2)
    client.post('/api/jobs/' + first['id'] + '/cancel')
    fake.block = False
    second = generate(client, book, 'next', ch['id'])
    result = wait_job(client, second['id'])
    assert result['status'] == 'completed' and second['chapter_id'] == first['chapter_id']
    assert len(client.get('/api/works/' + book['id']).json()['chapters']) == 2


def test_initial_generation_cannot_overwrite_first_author_input(app_client):
    client, fake, _app = app_client
    book = work(client)
    ch = book['chapters'][0]
    fake.block = True
    job = generate(client, book)
    assert fake.started.wait(2)
    client.patch(f"/api/chapters/{ch['id']}", json={'content': '作者先写下的开头', 'expected_version': ch['draft_version']})
    fake.release.set()
    result = wait_job(client, job['id'])
    assert result['status'] == 'completed' and not result['applied']
    assert result['candidate_id'] and chapter(client, book)['content'] == '作者先写下的开头'


def test_routing_errors_and_malformed_hosts_follow_contract(app_client):
    client, _fake, _app = app_client
    missing = client.get('/api/missing')
    wrong_method = client.delete('/api/works')
    assert missing.status_code == 404 and set(missing.json()) == {'code', 'message'}
    assert wrong_method.status_code == 405 and set(wrong_method.json()) == {'code', 'message'}
    for host in ('localhost:abc', 'localhost?x', 'localhost#x'):
        assert client.get('/api/health', headers={'Host': host}).status_code == 403
    assert client.get('/api/health', headers={'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'cross-site'}).status_code == 200


def test_concurrent_settings_updates_preserve_secret_and_atomic_file(app_client):
    _client, _fake, app = app_client
    db = app.state.db
    with ThreadPoolExecutor(max_workers=8) as workers:
        results = list(workers.map(lambda index: db.save_settings({'model': 'model-' + str(index)}), range(20)))
    assert all(result['has_api_key'] for result in results)
    assert db.settings(public=False)['api_key'] == 'private-test-secret'
    assert not list(db.directory.glob('model-settings-*.tmp'))


def test_damaged_local_settings_returns_safe_error(app_client):
    client, _fake, app = app_client
    app.state.db.settings_path.write_text('[]', encoding='utf-8')
    result = client.get('/api/settings')
    assert result.status_code == 500 and result.json()['code'] == 'SETTINGS_UNREADABLE'


def test_real_generation_removes_demo_no_ai_claim(app_client):
    client, fake, _app = app_client
    book = client.post('/api/works/demo').json()
    fake.responses = ['实际模拟模型返回的正文']
    result = wait_job(client, generate(client, book, 'regenerate', book['chapters'][0]['id'])['id'])
    assert result['status'] == 'completed'
    assert client.get('/api/works/' + book['id']).json()['source'] == 'ai'
    assert '示例，不调用 AI' not in client.get('/api/works/' + book['id'] + '/export').text
