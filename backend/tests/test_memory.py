"""Memory provenance, review, and generation boundaries using isolated fake providers."""
import copy
import json
import time

import pytest

from app.planning_schema import demo_document
from test_planning import plan_state, start_plan, wait_plan
from test_workflow import app_client, chapter, generate, wait_job, work


SOURCE = 'AUTHOR_FINAL：林舟把玄铁钥匙藏在青溪客栈，顾言并不知情。'


def memory_document(detail='玄铁钥匙仍在青溪客栈。', evidence=SOURCE):
    return {
        'summary': '林舟保管玄铁钥匙。',
        'entries': [{'kind': 'item', 'subject': '玄铁钥匙', 'detail': detail, 'evidence': evidence}],
    }


def save_and_confirm(client, item, text):
    saved = client.patch('/api/chapters/' + item['id'], json={
        'content': text, 'expected_version': item['draft_version'],
    })
    assert saved.status_code == 200, saved.text
    response = client.post('/api/chapters/' + item['id'] + '/confirm', json={
        'expected_version': saved.json()['draft_version'],
    })
    assert response.status_code == 200, response.text
    return response.json()


def confirmed_book(client, text=SOURCE):
    book = work(client)
    save_and_confirm(client, book['chapters'][0], text)
    return client.get('/api/works/' + book['id']).json()


def append_confirmed(client, app, book, number, text):
    # This is fixture preparation only; all memory operations go through HTTP.
    with app.state.db.connection(write=True) as conn:
        item = app.state.db._new_chapter(conn, book['id'], number)
    return save_and_confirm(client, item, text)


def memory_state(client, book):
    response = client.get('/api/works/' + book['id'] + '/memory')
    assert response.status_code == 200, response.text
    return response.json()


def memory_chapter(client, book, index=0):
    return memory_state(client, book)['chapters'][index]


def extraction_payload(state):
    return {
        'chapter_id': state['chapter_id'], 'expected_version': state['memory_version'],
        'expected_revision_id': state['confirmed_revision_id'], 'expected_basis_hash': state['basis_hash'],
    }


def start_memory(client, state):
    response = client.post('/api/memory-jobs', json=extraction_payload(state))
    assert response.status_code == 200, response.text
    return response.json()


def wait_memory(client, identity):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get('/api/memory-jobs/' + identity)
        assert response.status_code == 200, response.text
        result = response.json()
        if result['status'] not in ('queued', 'running'):
            return result
        time.sleep(.01)
    pytest.fail('Memory fake job did not terminate')


def save_payload(state, document, proposal=None):
    return {
        'document': document,
        'expected_version': proposal['base_version'] if proposal else state['memory_version'],
        'source_revision_id': proposal['source_revision_id'] if proposal else state['confirmed_revision_id'],
        'expected_basis_hash': proposal['basis_hash'] if proposal else state['basis_hash'],
        **({'job_id': proposal['id']} if proposal else {}),
    }


def save_memory(client, state, document, proposal=None):
    response = client.put('/api/chapters/' + state['chapter_id'] + '/memory', json=save_payload(state, document, proposal))
    assert response.status_code == 200, response.text
    return response.json()


def test_manual_memory_needs_no_model_and_has_exact_immutable_source(app_client):
    client, fake, app = app_client
    app.state.db.save_settings({'api_key': ''})
    book = confirmed_book(client)
    initial = memory_chapter(client, book)
    assert initial['source_ready'] and initial['memory_version'] == 0 and initial['document'] is None
    result = save_memory(client, initial, memory_document())['chapters'][0]
    assert result['current'] and result['memory_version'] == 1
    assert result['source_revision_id'] == initial['confirmed_revision_id']
    source = client.get(f"/api/works/{book['id']}/memory/sources/{result['source_revision_id']}").json()
    assert source['content'] == SOURCE and source['current']
    assert source['chapter_id'] == initial['chapter_id'] and source['number'] == 1
    assert fake.calls == []


def test_extracts_author_confirmed_text_and_accepts_only_reviewed_edit(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client, 'ORIGINAL_AI_DRAFT：林舟把钥匙交给顾言。')
    save_and_confirm(client, chapter(client, book), SOURCE)
    initial = memory_chapter(client, book)
    fake.responses = [json.dumps(memory_document('UNREVIEWED_AI_MEMORY'), ensure_ascii=False)]
    proposal = wait_memory(client, start_memory(client, initial)['id'])
    assert proposal['status'] == 'completed' and proposal['current'] and not proposal['reviewed']
    prompt = json.dumps(fake.calls[-1], ensure_ascii=False)
    assert SOURCE in prompt and 'ORIGINAL_AI_DRAFT' not in prompt
    state = memory_chapter(client, book)
    assert state['document'] is None and state['memory_version'] == 0
    assert state['proposal']['id'] == proposal['id']
    edited = copy.deepcopy(proposal['document'])
    edited['entries'][0]['detail'] = 'AUTHOR_REVIEWED_MEMORY：钥匙藏在客栈，未交给顾言。'
    accepted = save_memory(client, state, edited, proposal)['chapters'][0]
    assert accepted['current'] and accepted['document'] == edited
    assert client.get('/api/memory-jobs/' + proposal['id']).json()['reviewed']
    duplicate = client.put('/api/chapters/' + state['chapter_id'] + '/memory', json=save_payload(state, edited, proposal))
    assert duplicate.status_code == 409
    fake.responses.append('第二章，林舟回到客栈取钥匙。')
    assert wait_job(client, generate(client, book, 'next', state['chapter_id'])['id'])['status'] == 'completed'
    prose = json.dumps(fake.calls[-1], ensure_ascii=False)
    assert 'AUTHOR_REVIEWED_MEMORY' in prose and 'UNREVIEWED_AI_MEMORY' not in prose
    assert accepted['source_revision_id'] in prose


def test_unreviewed_proposal_never_enters_prose_context(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client)
    state = memory_chapter(client, book)
    fake.responses = [json.dumps(memory_document('UNACCEPTED_SECRET_MEMORY'), ensure_ascii=False)]
    proposal = wait_memory(client, start_memory(client, state)['id'])
    assert proposal['status'] == 'completed'
    fake.responses.append('第二章，林舟静候黎明。')
    wait_job(client, generate(client, book, 'next', state['chapter_id'])['id'])
    assert 'UNACCEPTED_SECRET_MEMORY' not in json.dumps(fake.calls[-1])
    assert memory_chapter(client, book)['document'] is None


@pytest.mark.parametrize('raw', [
    '{"PRIVATE_MODEL_BODY": invalid json',
    json.dumps(memory_document('PRIVATE_MODEL_BODY', 'NONEXISTENT_PRIVATE_EVIDENCE')),
])
def test_invalid_model_memory_cannot_replace_reviewed_memory_or_retry(app_client, raw):
    client, fake, _app = app_client
    book = confirmed_book(client)
    save_memory(client, memory_chapter(client, book), memory_document('ACCEPTED_MEMORY'))
    before = memory_chapter(client, book)
    fake.responses = [raw]
    job = wait_memory(client, start_memory(client, before)['id'])
    assert job['status'] == 'failed' and job['document'] is None
    assert len(fake.calls) == 1
    for secret in ('PRIVATE_MODEL_BODY', 'NONEXISTENT_PRIVATE_EVIDENCE', 'private-test-secret'):
        assert secret not in json.dumps(job, ensure_ascii=False)
    after = memory_chapter(client, book)
    assert after['memory_version'] == before['memory_version'] and after['document'] == before['document']


def test_manual_invalid_quote_and_empty_document_are_rejected_without_revision(app_client):
    client, _fake, _app = app_client
    book = confirmed_book(client)
    state = memory_chapter(client, book)
    for document in (memory_document(evidence='not in confirmed chapter'), {'summary': '', 'entries': []}):
        response = client.put('/api/chapters/' + state['chapter_id'] + '/memory', json=save_payload(state, document))
        assert 400 <= response.status_code < 500
    assert memory_chapter(client, book)['memory_version'] == 0


def test_memory_revision_cas_prevents_silent_overwrite(app_client):
    client, _fake, _app = app_client
    book = confirmed_book(client)
    original = memory_chapter(client, book)
    save_memory(client, original, memory_document('FIRST_REVIEW'))
    conflict = client.put('/api/chapters/' + original['chapter_id'] + '/memory', json=save_payload(original, memory_document('STALE_OVERWRITE')))
    assert conflict.status_code == 409
    current = memory_chapter(client, book)
    save_memory(client, current, memory_document('SECOND_REVIEW'))
    assert memory_chapter(client, book)['memory_version'] == 2
    assert memory_chapter(client, book)['document']['entries'][0]['detail'] == 'SECOND_REVIEW'


def test_cross_work_source_and_proposal_cannot_be_adopted(app_client):
    client, fake, _app = app_client
    first, second = confirmed_book(client), confirmed_book(client)
    state_a, state_b = memory_chapter(client, first), memory_chapter(client, second)
    denied_source = client.get(f"/api/works/{second['id']}/memory/sources/{state_a['confirmed_revision_id']}")
    assert denied_source.status_code in (404, 409)
    forged = save_payload(state_b, memory_document()) | {'source_revision_id': state_a['confirmed_revision_id']}
    assert client.put('/api/chapters/' + state_b['chapter_id'] + '/memory', json=forged).status_code == 409
    fake.responses = [json.dumps(memory_document())]
    proposal = wait_memory(client, start_memory(client, state_a)['id'])
    assert client.put('/api/chapters/' + state_b['chapter_id'] + '/memory', json=save_payload(state_b, memory_document(), proposal)).status_code == 409
    assert memory_chapter(client, second)['memory_version'] == 0


def test_editing_old_chapter_invalidates_downstream_memory_and_reconfirm_does_not_revive_it(app_client):
    client, _fake, app = app_client
    book = confirmed_book(client)
    second_text = '顾言在河边等候，尚不知道钥匙的去向。'
    append_confirmed(client, app, book, 2, second_text)
    first_before, second_before = memory_state(client, book)['chapters']
    save_memory(client, first_before, memory_document('OLD_FIRST_MEMORY'))
    save_memory(client, second_before, memory_document('OLD_DOWNSTREAM_MEMORY', second_text))
    assert all(row['current'] for row in memory_state(client, book)['chapters'])
    first = chapter(client, book)
    changed = client.patch('/api/chapters/' + first['id'], json={'content': 'CHANGED_SOURCE：林舟把钥匙交给了顾言。', 'expected_version': first['draft_version']}).json()
    state = memory_state(client, book)['chapters']
    assert not any(row['current'] for row in state)
    assert not any(row['source_ready'] for row in state)
    assert all(row['document'] is not None for row in state)  # Keep stale material for review.
    denied = client.put('/api/chapters/' + state[1]['chapter_id'] + '/memory', json=save_payload(state[1], memory_document(evidence=second_text)))
    assert denied.status_code == 409
    assert client.post('/api/chapters/' + first['id'] + '/confirm', json={'expected_version': changed['draft_version']}).status_code == 200
    state = memory_state(client, book)['chapters']
    assert all(row['source_ready'] for row in state)
    assert not any(row['current'] for row in state)
    stale_save = client.put('/api/chapters/' + first_before['chapter_id'] + '/memory', json=save_payload(first_before, memory_document()))
    assert stale_save.status_code == 409
    old_source = client.get(f"/api/works/{book['id']}/memory/sources/{first_before['confirmed_revision_id']}").json()
    assert old_source['content'] == SOURCE and not old_source['current']


def test_restoring_source_invalidates_memory_even_when_text_matches(app_client):
    client, _fake, _app = app_client
    book = confirmed_book(client)
    state = memory_chapter(client, book)
    save_memory(client, state, memory_document())
    first = chapter(client, book)
    restored = client.post('/api/chapters/' + first['id'] + '/restore', json={
        'revision_id': first['confirmed_revision_id'], 'expected_version': first['draft_version'],
    })
    assert restored.status_code == 200 and restored.json()['content'] == SOURCE
    assert not memory_chapter(client, book)['current']
    assert client.post('/api/chapters/' + first['id'] + '/confirm', json={'expected_version': restored.json()['draft_version']}).status_code == 200
    assert not memory_chapter(client, book)['current']


def test_late_memory_proposal_preserves_frozen_source_but_cannot_be_adopted(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client)
    state = memory_chapter(client, book)
    fake.responses, fake.block = [json.dumps(memory_document())], True
    job = start_memory(client, state)
    assert fake.started.wait(2)
    save_and_confirm(client, chapter(client, book), 'NEW_CONFIRMATION：钥匙已被销毁。')
    fake.release.set()
    proposal = wait_memory(client, job['id'])
    assert proposal['status'] == 'completed' and not proposal['current']
    assert proposal['source_revision_id'] == state['confirmed_revision_id']
    rejected = client.put('/api/chapters/' + state['chapter_id'] + '/memory', json=save_payload(state, proposal['document'], proposal))
    assert rejected.status_code == 409
    assert memory_chapter(client, book)['memory_version'] == 0


def test_relevant_old_memory_survives_recent_three_chapter_limit_without_future_leak(app_client):
    client, fake, app = app_client
    book = confirmed_book(client)
    save_memory(client, memory_chapter(client, book), memory_document('ANCIENT_KEY_MEMORY：玄铁钥匙仍藏在青溪客栈。'))
    for number in range(2, 6):
        text = f'第{number}天，顾言在河边等待船只。'
        append_confirmed(client, app, book, number, text)
    fifth = memory_chapter(client, book, 4)
    save_memory(client, fifth, memory_document('FUTURE_ONLY_MEMORY', '第5天，顾言在河边等待船只。'))
    fake.responses = ['第三章的替代草稿。']
    target = chapter(client, book, 2)
    response = client.post('/api/generations', json={
        'work_id': book['id'], 'operation': 'regenerate', 'chapter_id': target['id'], 'instruction': '追查玄铁钥匙。',
    })
    assert response.status_code == 200, response.text
    wait_job(client, response.json()['id'])
    prompt = json.dumps(fake.calls[-1], ensure_ascii=False)
    assert 'ANCIENT_KEY_MEMORY' in prompt and 'FUTURE_ONLY_MEMORY' not in prompt
    fake.responses.append('第六章，玄铁钥匙重现。')
    response = client.post('/api/generations', json={
        'work_id': book['id'], 'operation': 'next', 'chapter_id': chapter(client, book, 4)['id'], 'instruction': '主角回青溪客栈寻找玄铁钥匙。',
    })
    assert response.status_code == 200, response.text
    wait_job(client, response.json()['id'])
    prompt = json.dumps(fake.calls[-1], ensure_ascii=False)
    assert 'ANCIENT_KEY_MEMORY' in prompt
    assert memory_chapter(client, book)['source_revision_id'] in prompt


def test_changing_accepted_memory_during_prose_generation_blocks_late_candidate(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client)
    save_memory(client, memory_chapter(client, book), memory_document('FIRST_MEMORY_BASIS'))
    fake.responses, fake.block = ['根据旧记忆写成的第二章。'], True
    job = generate(client, book, 'next', book['chapters'][0]['id'])
    assert fake.started.wait(2)
    save_memory(client, memory_chapter(client, book), memory_document('AUTHOR_UPDATED_MEMORY_BASIS'))
    fake.release.set()
    result = wait_job(client, job['id'])
    assert result['status'] == 'completed' and not result['applied'] and result['candidate_id']
    assert 'FIRST_MEMORY_BASIS' in json.dumps(fake.calls[-1])
    assert 'AUTHOR_UPDATED_MEMORY_BASIS' not in json.dumps(fake.calls[-1])
    second = chapter(client, book, 1)
    assert second['content'] == ''
    denied = client.post('/api/candidates/' + result['candidate_id'] + '/apply', json={'expected_version': second['draft_version']})
    assert denied.status_code == 409


def test_memory_cancel_discards_late_result_and_locks_other_generation_types(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client)
    state = memory_chapter(client, book)
    fake.responses, fake.block, fake.ignore_cancel = [json.dumps(memory_document())], True, True
    job = start_memory(client, state)
    assert fake.started.wait(2)
    busy_prose = client.post('/api/generations', json={'work_id': book['id'], 'operation': 'regenerate', 'chapter_id': state['chapter_id']})
    busy_planning = client.post('/api/planning-jobs', json={'work_id': book['id'], 'expected_version': 0})
    busy_memory = client.post('/api/memory-jobs', json=extraction_payload(state))
    assert all(response.status_code == 409 for response in (busy_prose, busy_planning, busy_memory))
    assert client.post('/api/memory-jobs/' + job['id'] + '/cancel').json()['status'] == 'cancelled'
    fake.release.set()
    time.sleep(.05)
    result = client.get('/api/memory-jobs/' + job['id']).json()
    assert result['status'] == 'cancelled' and result['document'] is None
    assert memory_chapter(client, book)['proposal'] is None
    assert memory_chapter(client, book)['document'] is None


def test_prose_job_blocks_memory_extraction(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client)
    state = memory_chapter(client, book)
    fake.responses, fake.block = ['替代草稿'], True
    job = generate(client, book, 'regenerate', state['chapter_id'])
    assert fake.started.wait(2)
    denied = client.post('/api/memory-jobs', json=extraction_payload(state))
    assert denied.status_code == 409
    client.post('/api/jobs/' + job['id'] + '/cancel')
    fake.release.set()


def test_dismissal_never_accepts_memory_and_startup_interrupts_pending_jobs(app_client):
    client, fake, app = app_client
    book = confirmed_book(client)
    state = memory_chapter(client, book)
    fake.responses = [json.dumps(memory_document())]
    job = wait_memory(client, start_memory(client, state)['id'])
    result = client.post('/api/memory-jobs/' + job['id'] + '/dismiss')
    assert result.status_code == 200 and result.json()['reviewed']
    assert memory_chapter(client, book)['proposal'] is None
    assert memory_chapter(client, book)['document'] is None
    with app.state.db.connection(write=True) as conn:
        conn.execute("UPDATE memory_jobs SET status='queued',document=NULL,reviewed=0 WHERE id=?", (job['id'],))
    app.state.db.initialize()
    resumed = client.get('/api/memory-jobs/' + job['id']).json()
    assert resumed['status'] == 'interrupted' and resumed['document'] is None
    assert len(fake.calls) == 1


def test_unconfirmed_and_stale_source_requests_are_rejected_before_model_call(app_client):
    client, fake, _app = app_client
    book = work(client)
    initial = memory_chapter(client, book)
    assert not initial['source_ready']
    response = client.post('/api/memory-jobs', json=extraction_payload(initial))
    assert 400 <= response.status_code < 500
    save_and_confirm(client, chapter(client, book), SOURCE)
    before = memory_chapter(client, book)
    save_and_confirm(client, chapter(client, book), 'NEW_FINAL：钥匙已被带往府城。')
    response = client.post('/api/memory-jobs', json=extraction_payload(before))
    assert response.status_code == 409
    assert fake.calls == []


def test_long_confirmed_chapter_can_be_manually_recorded_without_silent_ai_truncation(app_client):
    client, fake, _app = app_client
    text = '路上的见闻。' * 6000 + SOURCE
    book = confirmed_book(client, text)
    state = memory_chapter(client, book)
    response = client.post('/api/memory-jobs', json=extraction_payload(state))
    assert 400 <= response.status_code < 500
    assert fake.calls == []
    saved = save_memory(client, state, memory_document())['chapters'][0]
    assert saved['current']


def test_planning_uses_reviewed_memory_and_excludes_pending_suggestion(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client)
    save_memory(client, memory_chapter(client, book), memory_document('APPROVED_PLAN_MEMORY'))
    fake.responses = [json.dumps(memory_document('PENDING_PLAN_MEMORY')), json.dumps(demo_document())]
    proposal = wait_memory(client, start_memory(client, memory_chapter(client, book))['id'])
    assert proposal['status'] == 'completed' and not proposal['reviewed']
    result = wait_plan(client, start_plan(client, book)['id'])
    assert result['status'] == 'completed' and result['applied']
    prompt = json.loads(fake.calls[-1][-1]['content'])
    memory_context = prompt['作者审核的作品记忆']
    assert 'signature' not in memory_context
    assert 'APPROVED_PLAN_MEMORY' in json.dumps(memory_context)
    assert 'PENDING_PLAN_MEMORY' not in json.dumps(prompt)
    assert memory_chapter(client, book)['source_revision_id'] in json.dumps(memory_context)


@pytest.mark.parametrize('existing_plan', [False, True])
def test_planning_memory_change_blocks_auto_application_and_manual_candidate_acceptance(app_client, existing_plan):
    client, fake, _app = app_client
    book = confirmed_book(client)
    save_memory(client, memory_chapter(client, book), memory_document('FROZEN_PLANNING_MEMORY'))
    if existing_plan:
        saved = client.put('/api/works/' + book['id'] + '/plan', json={
            'document': demo_document(), 'expected_version': 0, 'expected_idea_hash': book['idea_hash'],
        })
        assert saved.status_code == 200, saved.text
    before = plan_state(client, book)
    fake.responses, fake.block = [json.dumps(demo_document())], True
    job = start_plan(client, book, before['version'])
    assert fake.started.wait(2)
    save_memory(client, memory_chapter(client, book), memory_document('UPDATED_PLANNING_MEMORY'))
    fake.release.set()
    result = wait_plan(client, job['id'])
    assert result['status'] == 'completed' and not result['applied'] and result['candidate_id']
    prompt = json.dumps(fake.calls[-1])
    assert 'FROZEN_PLANNING_MEMORY' in prompt and 'UPDATED_PLANNING_MEMORY' not in prompt
    after = plan_state(client, book)
    assert after['document'] == before['document'] and after['version'] == before['version']
    rejected = client.post('/api/planning-candidates/' + result['candidate_id'] + '/apply', json={'expected_version': before['version']})
    assert rejected.status_code == 409 and rejected.json()['code'] == 'CONTEXT_CHANGED'
    assert plan_state(client, book)['document'] == before['document']


def test_repeated_initialization_preserves_confirmed_history_and_reviewed_memory(app_client):
    client, fake, app = app_client
    book = confirmed_book(client)
    save_memory(client, memory_chapter(client, book), memory_document())
    before_work = client.get('/api/works/' + book['id']).json()
    before_memory = memory_state(client, book)
    revisions_path = '/api/chapters/' + book['chapters'][0]['id'] + '/revisions'
    before_revisions = client.get(revisions_path).json()
    app.state.db.initialize()
    app.state.db.initialize()
    assert client.get('/api/works/' + book['id']).json() == before_work
    assert memory_state(client, book) == before_memory
    assert client.get(revisions_path).json() == before_revisions
    with app.state.db.connection() as conn:
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    assert fake.calls == []


@pytest.mark.parametrize('kind', ['prose', 'planning'])
def test_legacy_candidate_snapshot_cannot_ignore_new_reviewed_memory(app_client, kind):
    client, _fake, app = app_client
    from app.writing_packs import writing_pack
    book = confirmed_book(client)
    second = append_confirmed(client, app, book, 2, '第二章：林舟走出客栈。')
    db = app.state.db
    if kind == 'prose':
        job = db.begin_job(book['id'], 'regenerate', second['id'], '', writing_pack('通用'))
        snapshot = json.loads(db.job(job['id'], public=False)['input_json'])
    else:
        job = db.plans.begin_job(book['id'], 0, '', writing_pack('通用'))
        snapshot = json.loads(db.plans.job(job['id'], public=False)['input_json'])
    snapshot.pop('memory_context')  # Simulate a persisted candidate from before this upgrade.
    snapshot.pop('memory_before', None)
    def current(conn):
        return db._sources_current(conn, snapshot, book['id']) if kind == 'prose' else db.plans.sources_current(conn, snapshot)
    with db.connection() as conn:
        assert current(conn)
    save_memory(client, memory_chapter(client, book), memory_document('新补录的审核记忆'))
    with db.connection() as conn:
        assert not current(conn)
