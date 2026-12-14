"""Preview is read-only and author approval binds the exact generation context."""
import copy
import json

import pytest

from app.planning_schema import demo_document
from test_constraints import rule, save_constraints
from test_memory import (
    SOURCE, append_confirmed, confirmed_book, memory_chapter, memory_document,
    save_and_confirm, save_memory,
)
from test_planning import confirm_plan, save_plan
from test_workflow import app_client, chapter, wait_job, work


def request_for(book, operation='first', instruction=''):
    return {'work_id': book['id'], 'operation': operation, 'chapter_id': book['chapters'][0]['id'], 'instruction': instruction}


def preview(client, payload):
    response = client.post('/api/generation-preview', json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['work_id'] == payload['work_id'] and result['operation'] == payload['operation']
    assert len(result['context_token']) == 64
    assert isinstance(result['warnings'], list)
    assert result['sections'] and all(isinstance(section['content'], str) for section in result['sections'])
    return result


def displayed(result):
    return '\n'.join(section['content'] for section in result['sections'])


def database_dump(app):
    with app.state.db.connection() as conn:
        return '\n'.join(conn.iterdump())


def test_preview_without_settings_is_read_only_and_first_setup_is_explicitly_pending(app_client, monkeypatch):
    client, fake, app = app_client
    book = work(client)
    original = database_dump(app)

    def forbidden_settings(*_args, **_kwargs):
        pytest.fail('Preview must not read model configuration or secrets')

    monkeypatch.setattr(app.state.db, 'settings', forbidden_settings)
    result = preview(client, request_for(book))
    assert result['chapter_number'] == 1
    assert result['warnings'] and '起步' in json.dumps(result['warnings'], ensure_ascii=False)
    assert 'AI_RAW_DRAFT' not in displayed(result)
    assert database_dump(app) == original
    assert fake.calls == []
    assert preview(client, request_for(book))['context_token'] == result['context_token']


def test_next_preview_does_not_create_chapter_then_approved_request_creates_only_one(app_client):
    client, fake, app = app_client
    book = confirmed_book(client)
    payload = request_for(book, 'next', '让主角回到客栈。')
    original = database_dump(app)
    result = preview(client, payload)
    assert result['chapter_number'] == 2 and SOURCE in displayed(result)
    assert database_dump(app) == original and fake.calls == []
    assert len(client.get('/api/works/' + book['id']).json()['chapters']) == 1
    fake.responses = ['主角回到客栈。']
    response = client.post('/api/generations', json=payload | {'context_token': result['context_token']})
    assert response.status_code == 200, response.text
    job = wait_job(client, response.json()['id'])
    assert job['status'] == 'completed' and job['applied']
    assert len(client.get('/api/works/' + book['id']).json()['chapters']) == 2
    assert len(fake.calls) == 1


def test_preview_fields_match_actual_prose_request_and_only_enabled_constraints_are_sent(app_client):
    client, fake, _app = app_client
    book = work(client)
    document = demo_document()
    document['volumes'][0]['chapters'][0]['goal'] = 'VISIBLE_CURRENT_CHAPTER_GOAL'
    document['volumes'][0]['chapters'][1]['summary'] = 'HIDDEN_FUTURE_CHAPTER_DETAIL'
    assert save_plan(client, book, document, 0).status_code == 200
    confirm_plan(client, book, 1)
    save_constraints(client, book, [rule(), rule('off', 'DISABLED_SECRET_RULE', False)])
    payload = request_for(book, instruction='本章多写一点行动。')
    result = preview(client, payload)
    text = displayed(result)
    assert 'VISIBLE_CURRENT_CHAPTER_GOAL' in text and 'PINNED_RULE' in text
    assert 'HIDDEN_FUTURE_CHAPTER_DETAIL' not in text and 'DISABLED_SECRET_RULE' not in text
    assert 'private-test-secret' not in text
    fake.responses = ['经过确认参考资料后生成的正文。']
    response = client.post('/api/generations', json=payload | {'context_token': result['context_token']})
    assert response.status_code == 200, response.text
    assert wait_job(client, response.json()['id'])['status'] == 'completed'
    actual = json.loads(fake.calls[-1][-1]['content'])
    sections = {section['title']: section['content'] for section in result['sections']}
    # This compares the visible material against the actual provider request,
    # rather than rebuilding the request using the same production helper.
    assert set(actual).issubset(sections)
    for key, value in actual.items():
        assert (sections[key] if isinstance(value, str) else json.loads(sections[key])) == value
    assert next(section['content'] for section in result['sections'] if section['key'] == 'writing_rules') == fake.calls[-1][0]['content']
    assert len(fake.calls) == 1


def test_preview_respects_recent_raw_limit_and_includes_reviewed_older_memory_with_provenance(app_client):
    client, fake, app = app_client
    book = confirmed_book(client, 'OLDER_SOURCE_ONLY：那把钥匙留在客栈。')
    memory = memory_chapter(client, book)
    save_memory(client, memory, memory_document('REVIEWED_OLDER_MEMORY：那把钥匙留在客栈。', 'OLDER_SOURCE_ONLY：那把钥匙留在客栈。'))
    for number in range(2, 5):
        append_confirmed(client, app, book, number, f'LATEST_SOURCE_{number}：主角寻找钥匙。' + '行' * 8000)
    book = client.get('/api/works/' + book['id']).json()
    payload = request_for(book, 'next', '继续寻找客栈中的钥匙。') | {'chapter_id': book['chapters'][-1]['id']}
    result = preview(client, payload)
    text = displayed(result)
    assert 'REVIEWED_OLDER_MEMORY' in text
    assert memory['confirmed_revision_id'] in text
    assert 'LATEST_SOURCE_4' in text and 'LATEST_SOURCE_3' in text
    assert 'LATEST_SOURCE_2' not in text  # Earliest chapter contributes its tail only.
    assert '18000' in text or '18,000' in text
    assert 'excerpt_only' in text and fake.calls == []


@pytest.mark.parametrize('change', ['instruction', 'constraints', 'history', 'outline', 'memory'])
def test_stale_preview_cannot_create_next_chapter_or_start_model(app_client, change):
    client, fake, app = app_client
    book = confirmed_book(client)
    payload = request_for(book, 'next', '继续寻找玄铁钥匙。')
    result = preview(client, payload)
    if change == 'instruction':
        payload['instruction'] = '改成调查另一件事。'
    elif change == 'constraints':
        save_constraints(client, book)
    elif change == 'history':
        save_and_confirm(client, chapter(client, book), SOURCE + '作者补充的新事实。')
    elif change == 'outline':
        response = client.patch('/api/works/' + book['id'] + '/outline', json={
            'idea': '作者修订了整个故事方向。', 'expected_hash': book['idea_hash'],
        })
        assert response.status_code == 200, response.text
    else:
        save_memory(client, memory_chapter(client, book), memory_document())
    original = database_dump(app)
    response = client.post('/api/generations', json=payload | {'context_token': result['context_token']})
    assert response.status_code == 409, response.text
    assert response.json()['code'] == 'PREVIEW_STALE'
    assert database_dump(app) == original and fake.calls == []
    assert len(client.get('/api/works/' + book['id']).json()['chapters']) == 1
    refreshed = preview(client, payload)
    assert refreshed['context_token'] != result['context_token']


def test_target_draft_edit_requires_refresh_before_regeneration(app_client):
    client, fake, app = app_client
    book = client.post('/api/works/demo').json()
    payload = request_for(book, 'regenerate')
    result = preview(client, payload)
    assert book['chapters'][0]['content'] in displayed(result)
    edited = client.patch('/api/chapters/' + book['chapters'][0]['id'], json={
        'content': '作者正在修订的最新正文。', 'expected_version': book['chapters'][0]['draft_version'],
    })
    assert edited.status_code == 200
    original = database_dump(app)
    response = client.post('/api/generations', json=payload | {'context_token': result['context_token']})
    assert response.status_code == 409 and response.json()['code'] == 'PREVIEW_STALE'
    assert database_dump(app) == original and fake.calls == []
    assert '作者正在修订的最新正文。' in displayed(preview(client, payload))


@pytest.mark.parametrize('reconfirm', [False, True])
def test_changed_plan_invalidates_approval_even_if_reconfirmed(app_client, reconfirm):
    client, fake, app = app_client
    book = work(client)
    document = demo_document()
    assert save_plan(client, book, document, 0).status_code == 200
    confirm_plan(client, book, 1)
    payload = request_for(book)
    result = preview(client, payload)
    changed = copy.deepcopy(document)
    changed['volumes'][0]['chapters'][0]['goal'] = '作者决定改变本章目标。'
    assert save_plan(client, book, changed, 1).status_code == 200
    if reconfirm:
        confirm_plan(client, book, 2)
    original = database_dump(app)
    response = client.post('/api/generations', json=payload | {'context_token': result['context_token']})
    assert response.status_code == 409 and response.json()['code'] == 'PREVIEW_STALE'
    assert database_dump(app) == original and fake.calls == []


def test_context_token_cannot_be_reused_for_another_work(app_client):
    client, fake, app = app_client
    first = client.post('/api/works/demo').json()
    second = client.post('/api/works/demo').json()
    token = preview(client, request_for(first, 'regenerate'))['context_token']
    original = database_dump(app)
    response = client.post('/api/generations', json=request_for(second, 'regenerate') | {'context_token': token})
    assert response.status_code == 409 and response.json()['code'] == 'PREVIEW_STALE'
    assert database_dump(app) == original and fake.calls == []


def test_invalid_cross_work_or_unconfirmed_request_cannot_be_previewed(app_client):
    client, fake, app = app_client
    first, second = work(client), work(client)
    original = database_dump(app)
    cross_work = request_for(first, 'regenerate') | {'chapter_id': second['chapters'][0]['id']}
    for payload in (cross_work, request_for(first, 'next')):
        response = client.post('/api/generation-preview', json=payload)
        assert response.status_code == 409
    assert database_dump(app) == original and fake.calls == []


def test_preview_token_format_is_checked_without_leaking_or_starting_model(app_client):
    client, fake, app = app_client
    book = work(client)
    original = database_dump(app)
    for value in ('not-a-token', 'x' * 64, True):
        response = client.post('/api/generations', json=request_for(book) | {'context_token': value})
        assert response.status_code == 422, response.text
    assert database_dump(app) == original and fake.calls == []


def test_valid_preview_token_does_not_bypass_active_job_exclusion(app_client):
    client, fake, app = app_client
    book = client.post('/api/works/demo').json()
    payload = request_for(book, 'regenerate')
    result = preview(client, payload)
    fake.responses, fake.block = ['等待模型完成的正文。'], True
    first = client.post('/api/generations', json=payload | {'context_token': result['context_token']})
    assert first.status_code == 200 and fake.started.wait(2)
    original = database_dump(app)
    second = client.post('/api/generations', json=payload | {'context_token': result['context_token']})
    assert second.status_code == 409 and second.json()['code'] == 'GENERATION_RUNNING'
    assert database_dump(app) == original and len(fake.calls) == 1
    fake.release.set()
    assert wait_job(client, first.json()['id'])['status'] == 'completed'
