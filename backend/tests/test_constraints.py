"""Author constraints: isolated storage, prompt inclusion, and source-version safety."""
import copy
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.planning_schema import demo_document
from test_memory import confirmed_book, memory_chapter, memory_document, save_memory
from test_planning import confirm_plan, plan_state, save_plan, start_plan, wait_plan
from test_rewrite import apply_rewrite, start_rewrite, wait_rewrite
from test_volume_expansion import batch, planned_book, start_expansion
from test_workflow import app_client, chapter, generate, wait_job, work


def rule(identity='system-limit', content='PINNED_RULE：系统不能直接提升内力。', enabled=True):
    return {'id': identity, 'title': '系统能力边界', 'content': content, 'enabled': enabled}


def constraint_state(client, book):
    response = client.get(f"/api/works/{book['id']}/constraints")
    assert response.status_code == 200, response.text
    return response.json()


def save_constraints(client, book, entries=None, version=0):
    response = client.put(f"/api/works/{book['id']}/constraints", json={
        'expected_version': version, 'entries': [rule()] if entries is None else entries,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_manual_constraints_persist_without_model_and_do_not_rewrite_author_assets(app_client):
    client, fake, app = app_client
    book = confirmed_book(client)
    saved_memory = save_memory(client, memory_chapter(client, book), memory_document())
    assert save_plan(client, book, demo_document(), 0).status_code == 200
    confirm_plan(client, book, 1)
    original_book = client.get('/api/works/' + book['id']).json()
    original_plan = plan_state(client, book)
    original_history = client.get('/api/chapters/' + book['chapters'][0]['id'] + '/revisions').json()
    app.state.db.save_settings({'api_key': ''})
    assert constraint_state(client, book) == {'work_id': book['id'], 'version': 0, 'entries': []}
    entries = [rule(), rule('disabled', 'PAUSED_RULE：暂不执行。', False)]
    saved = save_constraints(client, book, entries)
    assert saved == {'work_id': book['id'], 'version': 1, 'entries': entries}
    assert constraint_state(client, book) == saved
    assert client.get('/api/works/' + book['id']).json() == original_book
    assert plan_state(client, book) == original_plan
    assert client.get('/api/works/' + book['id'] + '/memory').json() == saved_memory
    assert client.get('/api/chapters/' + book['chapters'][0]['id'] + '/revisions').json() == original_history
    app.state.db.initialize()
    assert constraint_state(client, book) == saved
    assert fake.calls == []


def test_constraints_are_scoped_to_work_and_clear_keeps_monotonic_version(app_client):
    client, fake, _app = app_client
    first, second = work(client), work(client)
    save_constraints(client, first)
    assert constraint_state(client, second)['entries'] == []
    assert constraint_state(client, second)['version'] == 0
    cleared = save_constraints(client, first, [], 1)
    assert cleared['entries'] == [] and cleared['version'] == 2
    assert client.get('/api/works/missing-work/constraints').status_code == 404
    missing = client.put('/api/works/missing-work/constraints', json={'expected_version': 0, 'entries': [rule()]})
    assert missing.status_code == 404
    assert fake.calls == []


@pytest.mark.parametrize('mutation', [
    'empty_title', 'empty_content', 'long_title', 'long_content', 'invalid_id', 'long_id',
    'duplicate_id', 'too_many', 'total_budget', 'string_boolean', 'extra_entry_field',
    'boolean_version', 'negative_version', 'extra_root_field',
])
def test_invalid_constraints_never_replace_saved_document(app_client, mutation):
    client, fake, _app = app_client
    book = work(client)
    saved = save_constraints(client, book)
    payload = {'expected_version': 1, 'entries': [rule()]}
    entry = payload['entries'][0]
    if mutation == 'empty_title':
        entry['title'] = '   '
    elif mutation == 'empty_content':
        entry['content'] = '\n  '
    elif mutation == 'long_title':
        entry['title'] = '字' * 81
    elif mutation == 'long_content':
        entry['content'] = '字' * 1001
    elif mutation == 'invalid_id':
        entry['id'] = '../foreign'
    elif mutation == 'long_id':
        entry['id'] = 'x' * 65
    elif mutation == 'duplicate_id':
        payload['entries'].append(copy.deepcopy(entry))
    elif mutation == 'too_many':
        payload['entries'] = [rule(str(index), '内容') for index in range(31)]
    elif mutation == 'total_budget':
        payload['entries'] = [rule(str(index), '字' * 1000) for index in range(16)]
    elif mutation == 'string_boolean':
        entry['enabled'] = 'false'
    elif mutation == 'extra_entry_field':
        entry['system_prompt'] = 'unexpected'
    elif mutation == 'boolean_version':
        payload['expected_version'] = True
    elif mutation == 'negative_version':
        payload['expected_version'] = -1
    elif mutation == 'extra_root_field':
        payload['work_id'] = 'foreign'
    response = client.put(f"/api/works/{book['id']}/constraints", json=payload)
    assert response.status_code == 422, response.text
    assert constraint_state(client, book) == saved
    assert fake.calls == []


def test_concurrent_editors_only_one_can_save_same_constraint_version(app_client):
    client, fake, _app = app_client
    book = work(client)

    def save(index):
        return client.put(f"/api/works/{book['id']}/constraints", json={
            'expected_version': 0, 'entries': [rule(str(index), f'编辑者{index}的设定')],
        })

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(save, [1, 2]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(response.json() for response in responses if response.status_code == 200)
    assert constraint_state(client, book) == winner
    assert winner['version'] == 1 and fake.calls == []


@pytest.mark.parametrize('with_plan', [False, True])
def test_enabled_constraints_reach_setup_and_prose_even_with_confirmed_plan(app_client, with_plan):
    client, fake, _app = app_client
    book = work(client)
    save_constraints(client, book, [rule(), rule('off', 'DISABLED_UNIQUE_CONTENT', False)])
    other = work(client)
    save_constraints(client, other, [rule('other', 'FOREIGN_WORK_CONSTRAINT')])
    if with_plan:
        assert save_plan(client, book, demo_document(), 0).status_code == 200
        confirm_plan(client, book, 1)
        fake.responses = ['基于已确认规划和关键设定的正文。']
    result = wait_job(client, generate(client, book)['id'])
    assert result['status'] == 'completed', result
    assert len(fake.calls) == (1 if with_plan else 2)
    for call in fake.calls:
        prompt = json.dumps(call, ensure_ascii=False)
        assert 'PINNED_RULE' in prompt
        assert 'DISABLED_UNIQUE_CONTENT' not in prompt and 'FOREIGN_WORK_CONSTRAINT' not in prompt


def test_constraint_edit_during_prose_keeps_late_result_as_unusable_candidate(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client)
    save_constraints(client, book)
    fake.responses, fake.block = ['基于旧设定的下一章。'], True
    job = generate(client, book, 'next', book['chapters'][0]['id'])
    assert fake.started.wait(2)
    save_constraints(client, book, [rule(content='系统新增一项限制。')], 1)
    fake.release.set()
    result = wait_job(client, job['id'])
    assert result['status'] == 'completed' and not result['applied'] and result['candidate_id']
    assert chapter(client, book, 1)['content'] == ''
    response = client.post('/api/candidates/' + result['candidate_id'] + '/apply', json={'expected_version': 1})
    assert response.status_code == 409 and response.json()['code'] == 'CONTEXT_CHANGED'


def test_constraint_edit_during_setup_prevents_prose_call_and_setup_commit(app_client):
    client, fake, _app = app_client
    book = work(client)
    fake.block = True
    job = generate(client, book)
    assert fake.started.wait(2)
    save_constraints(client, book)
    fake.release.set()
    result = wait_job(client, job['id'])
    assert result['status'] == 'failed' and result['candidate_id'] is None
    assert len(fake.calls) == 1
    latest = client.get('/api/works/' + book['id']).json()
    assert latest['setup'] is None and latest['chapters'][0]['content'] == ''


def test_new_constraints_during_initial_planning_prevent_automatic_draft_adoption(app_client):
    client, fake, _app = app_client
    book = work(client)
    fake.responses, fake.block = [json.dumps(demo_document(), ensure_ascii=False)], True
    job = start_plan(client, book)
    assert fake.started.wait(2)
    save_constraints(client, book)
    fake.release.set()
    result = wait_plan(client, job['id'])
    assert result['status'] == 'completed' and not result['applied'] and result['candidate_id']
    assert plan_state(client, book)['document'] is None
    response = client.post('/api/planning-candidates/' + result['candidate_id'] + '/apply', json={'expected_version': 0})
    assert response.status_code == 409 and response.json()['code'] == 'CONTEXT_CHANGED'


def test_new_constraints_invalidate_completed_legacy_prose_candidate(app_client):
    client, fake, app = app_client
    book = client.post('/api/works/demo').json()
    fake.responses = ['没有参考新设定的旧候选。']
    result = wait_job(client, generate(client, book, 'regenerate', book['chapters'][0]['id'])['id'])
    # Simulate a persisted pre-upgrade job which has no constraints version field.
    with app.state.db.connection(write=True) as conn:
        raw = conn.execute('SELECT input_json FROM jobs WHERE id=?', (result['id'],)).fetchone()['input_json']
        inputs = json.loads(raw)
        inputs.pop('constraints', None)
        conn.execute('UPDATE jobs SET input_json=? WHERE id=?', (json.dumps(inputs), result['id']))
    save_constraints(client, book)
    response = client.post('/api/candidates/' + result['candidate_id'] + '/apply', json={
        'expected_version': book['chapters'][0]['draft_version'],
    })
    assert response.status_code == 409 and response.json()['code'] == 'CONTEXT_CHANGED'
    assert chapter(client, book)['content'] == book['chapters'][0]['content']


@pytest.mark.parametrize('operation', ['plan', 'expansion', 'rewrite'])
def test_constraints_reach_other_creative_tasks_and_changes_block_adoption(app_client, operation):
    client, fake, _app = app_client
    if operation == 'expansion':
        book = planned_book(client)
        fake.responses = [json.dumps(batch(4, 5), ensure_ascii=False)]
    elif operation == 'rewrite':
        book = client.post('/api/works/demo').json()
        fake.responses = ['改写后的片段。']
    else:
        book = work(client)
        assert save_plan(client, book, demo_document(), 0).status_code == 200
        confirm_plan(client, book, 1)
        fake.responses = [json.dumps(demo_document(), ensure_ascii=False)]
    save_constraints(client, book, [rule(), rule('off', 'DISABLED_UNIQUE_CONTENT', False)])
    if operation == 'rewrite':
        result = wait_rewrite(client, start_rewrite(client, book['chapters'][0], 0, 5)['id'])
    else:
        job = start_expansion(client, book, count=2) if operation == 'expansion' else start_plan(client, book, version=1)
        result = wait_plan(client, job['id'])
    assert result['status'] == 'completed', result
    prompt = json.dumps(fake.calls[-1], ensure_ascii=False)
    assert 'PINNED_RULE' in prompt and 'DISABLED_UNIQUE_CONTENT' not in prompt
    before = chapter(client, book)
    save_constraints(client, book, [rule(content='作者调整后的新限制。')], 1)
    if operation == 'rewrite':
        current = client.get('/api/rewrites/' + result['id']).json()
        assert not current['can_apply']
        response = apply_rewrite(client, result, before['draft_version'])
    else:
        response = client.post('/api/planning-candidates/' + result['candidate_id'] + '/apply', json={
            'expected_version': plan_state(client, book)['version'],
        })
    assert response.status_code == 409
    assert response.json()['code'] == 'CONTEXT_CHANGED'
    assert chapter(client, book) == before


def test_cancelled_generation_stays_cancelled_after_constraint_change(app_client):
    client, fake, _app = app_client
    book = client.post('/api/works/demo').json()
    fake.responses = ['忽略取消的迟到正文。']
    fake.block, fake.ignore_cancel = True, True
    job = generate(client, book, 'regenerate', book['chapters'][0]['id'])
    assert fake.started.wait(2)
    assert client.post('/api/jobs/' + job['id'] + '/cancel').json()['status'] == 'cancelled'
    save_constraints(client, book)
    fake.release.set()
    result = wait_job(client, job['id'])
    assert result['status'] == 'cancelled' and result['candidate_id'] is None
    assert chapter(client, book)['content'] == book['chapters'][0]['content']
