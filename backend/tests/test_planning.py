import copy
import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.database import Database, SCHEMA, idea_hash
from app.main import create_app
from app.planning_schema import demo_document, validate_document
from app.provider import ProviderError
from test_workflow import FakeModel, work, chapter, generate, wait_job


@pytest.fixture
def planning_client(tmp_path, monkeypatch):
    monkeypatch.setenv('FICTION_DATA_DIR', str(tmp_path / 'isolated'))
    fake = FakeModel([json.dumps(demo_document(), ensure_ascii=False)])
    app = create_app(provider_factory=fake)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        client.put('/api/settings', json={'base_url': 'https://provider.invalid/v1', 'model': 'fake', 'api_key': 'not-a-real-key'})
        yield client, fake, app


def plan_state(client, book):
    response = client.get('/api/works/' + book['id'] + '/plan')
    assert response.status_code == 200, response.text
    return response.json()


def start_plan(client, book, version=0):
    response = client.post('/api/planning-jobs', json={'work_id': book['id'], 'expected_version': version})
    assert response.status_code == 200, response.text
    return response.json()


def wait_plan(client, identity):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = client.get('/api/planning-jobs/' + identity).json()
        if result['status'] not in ('queued', 'running'):
            return result
        time.sleep(0.01)
    pytest.fail('Planning fake job did not terminate')


def confirm_plan(client, book, version):
    response = client.post('/api/works/' + book['id'] + '/plan/confirm', json={'expected_version': version, 'expected_idea_hash': book['idea_hash']})
    assert response.status_code == 200, response.text
    return response.json()


def save_plan(client, book, document, version):
    return client.put('/api/works/' + book['id'] + '/plan', json={'document': document, 'expected_version': version, 'expected_idea_hash': book['idea_hash']})


def test_complete_planning_edit_confirm_and_prose_uses_adopted_plan(planning_client):
    client, fake, _app = planning_client
    book = work(client)
    state = plan_state(client, book)
    assert state['version'] == 0 and state['document'] is None and state['job'] is None
    job = wait_plan(client, start_plan(client, book)['id'])
    assert job['status'] == 'completed' and job['applied']
    state = plan_state(client, book)
    assert state['version'] == 1 and state['confirmed_version'] is None and state['candidate'] is None
    assert state['job']['id'] == job['id'] and state['source_idea_hash'] == book['idea_hash']
    denied = client.post('/api/generations', json={'work_id': book['id'], 'operation': 'first'})
    assert denied.status_code == 409 and denied.json()['code'] == 'PLAN_NOT_CONFIRMED'
    edited = state['document']
    edited['characters'][0]['personality'] = 'AUTHOR_PLANNED_PERSONALITY'
    edited['volumes'][0]['chapters'][0]['goal'] = 'AUTHOR_FIRST_CHAPTER_GOAL'
    edited['volumes'][0]['chapters'][1]['summary'] = 'FUTURE_CHAPTER_SECRET_DO_NOT_INJECT'
    saved = save_plan(client, book, edited, 1)
    assert saved.status_code == 200 and saved.json()['version'] == 2
    confirm_plan(client, book, 2)
    fake.responses.append('根据确认规划生成的第一章。')
    prose_job = wait_job(client, generate(client, book)['id'])
    assert prose_job['status'] == 'completed' and prose_job['applied']
    assert len(fake.calls) == 2  # One planning request, one prose; no competing setup request.
    prompt = json.dumps(fake.calls[-1], ensure_ascii=False)
    assert 'AUTHOR_PLANNED_PERSONALITY' in prompt and 'AUTHOR_FIRST_CHAPTER_GOAL' in prompt
    assert 'FUTURE_CHAPTER_SECRET_DO_NOT_INJECT' not in prompt
    assert '清河县' in prompt and '临川府' in prompt and '云州' in prompt
    assert 'AI暂拟资料' not in prompt


@pytest.mark.parametrize('mutation', ['duplicate', 'invalid_parent', 'empty_parent', 'bad_county', 'gap', 'later_details', 'self_link', 'nan', 'too_many_chapters'])
def test_document_rejects_invalid_graph_and_routes(mutation):
    document = demo_document()
    if mutation == 'duplicate':
        document['regions'][0]['id'] = document['characters'][0]['id']
    elif mutation == 'invalid_parent':
        document['regions'][-1]['parent_id'] = document['regions'][0]['id']
    elif mutation == 'empty_parent':
        document['regions'].append({'id': 'empty-state', 'name': '空州', 'kind': '州', 'parent_id': None, 'description': '', 'x': 1, 'y': 1, 'landmarks': []})
    elif mutation == 'bad_county':
        document['volumes'][0]['chapters'][0]['location_ids'] = ['missing-county']
    elif mutation == 'gap':
        document['volumes'][1]['start_chapter'] = 5
    elif mutation == 'later_details':
        # Later volumes may now have a continuous prefix, but may not skip the first chapter.
        document['volumes'][1]['chapters'] = [copy.deepcopy(document['volumes'][0]['chapters'][0]) | {'id': 'later-chapter', 'number': 5}]
    elif mutation == 'self_link':
        document['links'][0]['to_id'] = document['links'][0]['from_id']
    elif mutation == 'nan':
        document['regions'][0]['x'] = float('nan')
    elif mutation == 'too_many_chapters':
        document['volumes'][0]['end_chapter'] = 61
        document['volumes'][0]['chapters'] = [copy.deepcopy(document['volumes'][0]['chapters'][0]) | {'id': f'c-{number}', 'number': number} for number in range(1, 62)]
    with pytest.raises(ValidationError):
        validate_document(document)


def test_sixty_chapter_first_volume_is_supported():
    document = demo_document()
    template = document['volumes'][0]['chapters'][0]
    document['volumes'][0]['chapters'] = [copy.deepcopy(template) | {'id': f'c-{number}', 'number': number} for number in range(1, 61)]
    document['volumes'][0]['end_chapter'] = 60
    document['volumes'][1]['start_chapter'] = 61
    document['volumes'][1]['end_chapter'] = 120
    assert len(validate_document(document)['volumes'][0]['chapters']) == 60


def test_outline_hash_cas_marks_plan_stale_and_preserves_history_and_prose(planning_client):
    client, _fake, app = planning_client
    book = client.post('/api/works/demo').json()
    initial_content = book['chapters'][0]['content']
    assert client.post('/api/works/' + book['id'] + '/plan/demo', json={'expected_version': 0}).status_code == 200
    confirm_plan(client, book, 1)
    response = client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '作者重新整理的完整总纲\n保留末尾换行\n', 'expected_hash': book['idea_hash']})
    changed = response.json()
    assert changed['idea_hash'] == idea_hash(changed['idea']) and changed['setup'] is None
    assert changed['chapters'][0]['content'] == initial_content
    conflict = client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '过时覆盖', 'expected_hash': book['idea_hash']})
    assert conflict.status_code == 409
    assert plan_state(client, book)['stale']
    denied = client.post('/api/generations', json={'work_id': book['id'], 'operation': 'regenerate', 'chapter_id': book['chapters'][0]['id']})
    assert denied.status_code == 409 and denied.json()['code'] == 'PLAN_STALE'
    state = plan_state(client, book)
    saved = save_plan(client, changed, state['document'], 1)
    assert saved.status_code == 200 and saved.json()['version'] == 2 and not saved.json()['stale']
    assert saved.json()['confirmed_version'] == 1
    confirm_plan(client, changed, 2)
    with app.state.db.connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM plan_revisions WHERE work_id=?', (book['id'],)).fetchone()[0] == 2
        assert conn.execute('SELECT COUNT(*) FROM outline_revisions WHERE work_id=?', (book['id'],)).fetchone()[0] == 2


def test_planning_cancel_discards_late_output_and_locks_both_task_types(planning_client):
    client, fake, _app = planning_client
    book = work(client)
    fake.block, fake.ignore_cancel = True, True
    job = start_plan(client, book)
    assert fake.started.wait(2)
    other_plan = client.post('/api/planning-jobs', json={'work_id': book['id'], 'expected_version': 0})
    prose = client.post('/api/generations', json={'work_id': book['id'], 'operation': 'first'})
    assert other_plan.status_code == 409 and prose.status_code == 409
    cancelled = client.post('/api/planning-jobs/' + job['id'] + '/cancel').json()
    assert cancelled['status'] == 'cancelled'
    time.sleep(0.05)
    state = plan_state(client, book)
    assert state['version'] == 0 and state['candidate'] is None and state['job']['status'] == 'cancelled'


def test_prose_task_also_blocks_planning(planning_client):
    client, fake, _app = planning_client
    book = client.post('/api/works/demo').json()
    fake.responses = ['正在生成正文']
    fake.block = True
    job = generate(client, book, 'regenerate', book['chapters'][0]['id'])
    assert fake.started.wait(2)
    denied = client.post('/api/planning-jobs', json={'work_id': book['id'], 'expected_version': 0})
    assert denied.status_code == 409 and denied.json()['code'] == 'GENERATION_RUNNING'
    client.post('/api/jobs/' + job['id'] + '/cancel')


def test_plan_rewrite_candidate_restores_after_reload_and_obeys_version_cas(planning_client):
    client, fake, _app = planning_client
    book = client.post('/api/works/demo').json()
    client.post('/api/works/' + book['id'] + '/plan/demo', json={'expected_version': 0})
    candidate_doc = demo_document()
    candidate_doc['premise'] = '模型提出的新方向'
    fake.responses = [json.dumps(candidate_doc, ensure_ascii=False)]
    job = wait_plan(client, start_plan(client, book, 1)['id'])
    assert job['status'] == 'completed' and not job['applied']
    state = plan_state(client, book)
    assert state['candidate']['id'] == job['candidate_id'] and state['version'] == 1
    edited = state['document']
    edited['premise'] = '作者已经另作修改'
    assert save_plan(client, book, edited, 1).status_code == 200
    response = client.post('/api/planning-candidates/' + job['candidate_id'] + '/apply', json={'expected_version': 2})
    assert response.status_code == 409
    assert plan_state(client, book)['document']['premise'] == '作者已经另作修改'
    assert client.get('/api/planning-candidates/' + job['candidate_id']).json()['document']['premise'] == '模型提出的新方向'


def test_planning_candidate_applies_without_confirming_or_rewriting_chapters(planning_client):
    client, fake, _app = planning_client
    book = client.post('/api/works/demo').json()
    client.post('/api/works/' + book['id'] + '/plan/demo', json={'expected_version': 0})
    confirm_plan(client, book, 1)
    candidate_doc = demo_document()
    candidate_doc['premise'] = '新候选方向'
    fake.responses = [json.dumps(candidate_doc, ensure_ascii=False)]
    job = wait_plan(client, start_plan(client, book, 1)['id'])
    state = client.post('/api/planning-candidates/' + job['candidate_id'] + '/apply', json={'expected_version': 1}).json()
    assert state['version'] == 2 and state['confirmed_version'] == 1 and state['candidate'] is None
    assert chapter(client, book)['content'] == book['chapters'][0]['content']


@pytest.mark.parametrize('change', ['outline', 'confirmed_prose', 'plan'])
def test_planning_late_results_do_not_cover_changed_sources(planning_client, change):
    client, fake, _app = planning_client
    book = client.post('/api/works/demo').json()
    fake.block = True
    job = start_plan(client, book)
    assert fake.started.wait(2)
    if change == 'outline':
        client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '作者修改总纲', 'expected_hash': book['idea_hash']})
    elif change == 'confirmed_prose':
        ch = book['chapters'][0]
        client.post('/api/chapters/' + ch['id'] + '/confirm', json={'expected_version': ch['draft_version']})
    else:
        save_plan(client, book, demo_document(), 0)
    fake.release.set()
    result = wait_plan(client, job['id'])
    assert result['status'] == 'completed' and not result['applied'] and result['candidate_id']
    state = plan_state(client, book)
    response = client.post('/api/planning-candidates/' + result['candidate_id'] + '/apply', json={'expected_version': state['version']})
    assert response.status_code == 409


@pytest.mark.parametrize('change', ['outline', 'plan'])
def test_prose_candidate_uses_planning_and_outline_source_guards(planning_client, change):
    client, fake, _app = planning_client
    book = client.post('/api/works/demo').json()
    client.post('/api/works/' + book['id'] + '/plan/demo', json={'expected_version': 0})
    confirm_plan(client, book, 1)
    fake.responses = ['基于旧规划生成的正文']
    fake.block = True
    job = generate(client, book, 'regenerate', book['chapters'][0]['id'])
    assert fake.started.wait(2)
    if change == 'outline':
        client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '新的总纲依据', 'expected_hash': book['idea_hash']})
    else:
        modified = demo_document()
        modified['world_rules'].append('作者新增世界规则')
        save_plan(client, book, modified, 1)
    fake.release.set()
    result = wait_job(client, job['id'])
    response = client.post('/api/candidates/' + result['candidate_id'] + '/apply', json={'expected_version': book['chapters'][0]['draft_version']})
    assert response.status_code == 409 and response.json()['code'] == 'CONTEXT_CHANGED'


def test_invalid_model_plan_is_failed_not_fake_success(planning_client):
    client, fake, _app = planning_client
    fake.responses = ['{"title":"只有标题"}']
    book = work(client)
    result = wait_plan(client, start_plan(client, book)['id'])
    assert result['status'] == 'failed' and result['candidate_id'] is None
    assert plan_state(client, book)['document'] is None


def test_fixed_demo_is_explicit_and_not_available_for_normal_work(planning_client):
    client, fake, _app = planning_client
    normal = work(client)
    assert client.post('/api/works/' + normal['id'] + '/plan/demo', json={'expected_version': 0}).status_code == 409
    demo = client.post('/api/works/demo').json()
    state = client.post('/api/works/' + demo['id'] + '/plan/demo', json={'expected_version': 0}).json()
    assert '固定示例' in state['document']['title'] and not fake.calls
    assert client.post('/api/works/' + demo['id'] + '/plan/demo', json={'expected_version': 1}).status_code == 409


def test_work_accepts_complete_outline_without_second_mutable_copy(planning_client):
    client, _fake, _app = planning_client
    outline = '纲' * 30000
    response = client.post('/api/works', json={'idea': outline})
    assert response.status_code == 200 and response.json()['idea_hash'] == idea_hash(outline)
    assert client.post('/api/works', json={'idea': outline + '纲'}).status_code == 422


def test_additive_migration_preserves_legacy_schema_and_confirmed_prose(tmp_path):
    path = tmp_path / 'fiction.sqlite3'
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.execute('INSERT INTO works VALUES(?,?,?,?,?,?,?,?,?)', ('old-work', '旧作品', '旧总纲', '通用', 2000, None, 'ai', 'old-time', 'old-time'))
    conn.execute('INSERT INTO chapters VALUES(?,?,?,?,?,?,?,?,?)', ('old-chapter', 'old-work', 1, '旧首章', '作者确认的旧正文', 4, 'old-revision', 4, 'old-time'))
    conn.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?,?)', ('old-revision', 'old-chapter', '旧首章', '作者确认的旧正文', 'confirmed', 4, 'old-time'))
    columns_before = [row[1] for row in conn.execute('PRAGMA table_info(works)')]
    conn.commit()
    conn.close()
    db = Database(tmp_path)
    db.initialize()
    book = db.get_work('old-work')
    assert book['chapters'][0]['confirmed_content'] == '作者确认的旧正文'
    assert book['chapters'][0]['draft_version'] == 4
    assert db.plans.state('old-work')['version'] == 0
    with db.connection() as conn:
        assert [row[1] for row in conn.execute('PRAGMA table_info(works)')] == columns_before
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()


def test_planning_restart_marks_unfinished_task_without_calling_provider(tmp_path):
    db = Database(tmp_path)
    db.initialize()
    book = db.create_work('重启规划测试')
    from app.writing_packs import writing_pack
    job = db.plans.begin_job(book['id'], 0, '', writing_pack('通用'))
    fake = FakeModel()
    with TestClient(create_app(tmp_path, fake), base_url='http://127.0.0.1') as client:
        result = client.get('/api/planning-jobs/' + job['id']).json()
        assert result['status'] == 'interrupted' and not fake.calls
