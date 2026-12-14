"""Append bounded chapter-route batches without replacing existing author work."""
import copy
import json
import time

import pytest

from app.planning_schema import demo_document, validate_document
from pydantic import ValidationError
from test_memory import (
    append_confirmed, extraction_payload, memory_chapter, memory_document,
    save_and_confirm, save_memory,
)
from test_planning import confirm_plan, plan_state, save_plan, wait_plan
from test_rewrite import rewrite_payload
from test_workflow import app_client, chapter, generate, wait_job, work


def route(number, prefix='new'):
    return {
        'id': f'{prefix}-chapter-{number}', 'number': number, 'title': f'第{number}章路线',
        'summary': f'计划推进第{number}章事件。', 'goal': f'推进目标{number}',
        'location_ids': ['county-qinghe'],
    }


def batch(start=4, end=12):
    return {'volume_id': 'volume-2', 'chapters': [route(number) for number in range(start, end + 1)]}


def planned_book(client, prefix_count=0, confirmed=True, end_chapter=12):
    book = work(client)
    document = demo_document()
    document['volumes'][1]['end_chapter'] = end_chapter
    document['volumes'][1]['chapters'] = [route(number, 'author') for number in range(4, 4 + prefix_count)]
    saved = save_plan(client, book, document, 0)
    assert saved.status_code == 200, saved.text
    if confirmed:
        confirm_plan(client, book, 1)
    return book


def confirm_prose_through(client, app, book, number):
    result = []
    for current in range(1, number + 1):
        text = f'AUTHOR_CONFIRMED_{current}：林舟在第{current}天沿河寻访。'
        if current == 1:
            result.append(save_and_confirm(client, chapter(client, book), text))
        else:
            result.append(append_confirmed(client, app, book, current, text))
    return result


def expansion_payload(book, version=1, count=None, volume_id='volume-2'):
    result = {'work_id': book['id'], 'volume_id': volume_id, 'expected_version': version, 'instruction': '按照已经确认的剧情继续安排。'}
    if count is not None:
        result['chapter_count'] = count
    return result


def start_expansion(client, book, version=1, count=None, volume_id='volume-2'):
    response = client.post('/api/volume-expansion-jobs', json=expansion_payload(book, version, count, volume_id))
    assert response.status_code == 200, response.text
    return response.json()


def apply_expansion(client, result, version):
    response = client.post('/api/planning-candidates/' + result['candidate_id'] + '/apply', json={'expected_version': version})
    assert response.status_code == 200, response.text
    return response.json()


def test_expansion_appends_two_batches_with_explicit_adoption_confirmation_and_remaining_clamp(app_client):
    client, fake, _app = app_client
    book = planned_book(client)
    before = plan_state(client, book)
    before_book = client.get('/api/works/' + book['id']).json()
    fake.responses = [json.dumps(batch(4, 7)), json.dumps(batch(8, 12))]
    first = wait_plan(client, start_expansion(client, book, count=4)['id'])
    assert first['status'] == 'completed' and first['kind'] == 'volume_expansion'
    assert first['volume_id'] == 'volume-2' and (first['range_start'], first['range_end']) == (4, 7)
    assert first['instruction'] == '按照已经确认的剧情继续安排。'
    assert not first['applied']
    assert plan_state(client, book)['document'] == before['document']
    candidate = client.get('/api/planning-candidates/' + first['candidate_id']).json()
    assert candidate['kind'] == first['kind'] and candidate['volume_id'] == 'volume-2'
    assert (candidate['range_start'], candidate['range_end']) == (4, 7)
    expected = copy.deepcopy(before['document'])
    expected['volumes'][1]['chapters'] = batch(4, 7)['chapters']
    assert candidate['document'] == expected
    adopted = apply_expansion(client, first, 1)
    assert adopted['version'] == 2 and adopted['confirmed_version'] == 1
    assert adopted['document'] == expected
    assert client.post('/api/generations', json={'work_id': book['id'], 'operation': 'first'}).json()['code'] == 'PLAN_NOT_CONFIRMED'
    confirm_plan(client, book, 2)
    # Default batch size is twelve, but only five routes remain in this volume.
    second = wait_plan(client, start_expansion(client, book, version=2)['id'])
    assert (second['range_start'], second['range_end']) == (8, 12)
    assert not second['applied']
    second_adopted = apply_expansion(client, second, 2)
    expected['volumes'][1]['chapters'] += batch(8, 12)['chapters']
    assert second_adopted['version'] == 3 and second_adopted['confirmed_version'] == 2
    assert second_adopted['document'] == expected
    confirm_plan(client, book, 3)
    duplicate = client.post('/api/planning-candidates/' + second['candidate_id'] + '/apply', json={'expected_version': 3})
    assert duplicate.status_code == 409
    full = client.post('/api/volume-expansion-jobs', json=expansion_payload(book, version=3))
    assert 400 <= full.status_code < 500
    after_book = client.get('/api/works/' + book['id']).json()
    assert after_book['chapters'] == before_book['chapters']
    assert len(fake.calls) == 2


def test_expansion_preserves_manual_prefix_and_all_other_document_assets(app_client):
    client, fake, _app = app_client
    book = planned_book(client, prefix_count=2)
    original = plan_state(client, book)['document']
    fake.responses = [json.dumps(batch(6, 12))]
    result = wait_plan(client, start_expansion(client, book, count=20)['id'])
    assert (result['range_start'], result['range_end']) == (6, 12)
    candidate = client.get('/api/planning-candidates/' + result['candidate_id']).json()['document']
    expected = copy.deepcopy(original)
    expected['volumes'][1]['chapters'] += batch(6, 12)['chapters']
    assert candidate == expected
    assert candidate['volumes'][1]['chapters'][:2] == original['volumes'][1]['chapters']
    assert len(fake.calls) == 1


@pytest.mark.parametrize('mutation', ['missing', 'extra_chapter', 'wrong_start', 'duplicate_number', 'duplicate_existing_id', 'bad_county', 'wrong_volume', 'extra_field'])
def test_invalid_expansion_batch_never_creates_partial_plan_or_overwrites_assets(app_client, mutation):
    client, fake, _app = app_client
    book = planned_book(client)
    original = plan_state(client, book)
    response = batch(4, 6)
    if mutation == 'missing':
        response['chapters'].pop()
    elif mutation == 'extra_chapter':
        response['chapters'].append(route(7))
    elif mutation == 'wrong_start':
        response['chapters'][0]['number'] = 3
    elif mutation == 'duplicate_number':
        response['chapters'][1]['number'] = 4
    elif mutation == 'duplicate_existing_id':
        response['chapters'][0]['id'] = original['document']['volumes'][0]['chapters'][0]['id']
    elif mutation == 'bad_county':
        response['chapters'][0]['location_ids'] = ['missing-county']
    elif mutation == 'wrong_volume':
        response['volume_id'] = 'volume-1'
    elif mutation == 'extra_field':
        response['regions'] = []
    fake.responses = [json.dumps(response)]
    result = wait_plan(client, start_expansion(client, book, count=3)['id'])
    assert result['status'] == 'failed' and result['candidate_id'] is None
    after = plan_state(client, book)
    assert after['version'] == original['version'] and after['document'] == original['document']
    assert len(fake.calls) == 1


def test_model_numeric_strings_are_normalized_but_manual_and_storage_boundaries_stay_strict(app_client):
    client, fake, app = app_client
    book = planned_book(client)
    response = batch(4, 5)
    for item in response['chapters']:
        item['number'] = str(item['number'])
    fake.responses = [json.dumps(response)]
    result = wait_plan(client, start_expansion(client, book, count=2)['id'])
    assert result['status'] == 'completed'
    candidate = client.get('/api/planning-candidates/' + result['candidate_id']).json()['document']
    assert [item['number'] for item in candidate['volumes'][1]['chapters']] == [4, 5]
    invalid = copy.deepcopy(candidate)
    invalid['volumes'][1]['chapters'][0]['number'] = '4'
    assert save_plan(client, book, invalid, 1).status_code == 422
    pending = app.state.db.plans.begin_expansion(book['id'], 'volume-2', 1, 2)
    with pytest.raises(ValidationError):
        app.state.db.plans.finish(pending['id'], invalid)
    assert app.state.db.plans.job(pending['id'])['candidate_id'] is None
    app.state.db.plans.terminate(pending['id'], 'cancelled', 'Test cleanup')
    assert len(fake.calls) == 1


@pytest.mark.parametrize('condition', ['missing_plan', 'unconfirmed', 'stale_outline', 'first_volume', 'unknown_volume', 'wrong_version'])
def test_expansion_preconditions_are_checked_before_model_call(app_client, condition):
    client, fake, _app = app_client
    book = work(client) if condition == 'missing_plan' else planned_book(client, confirmed=condition != 'unconfirmed')
    payload = expansion_payload(book)
    if condition == 'stale_outline':
        assert client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '作者改过的总纲', 'expected_hash': book['idea_hash']}).status_code == 200
    elif condition == 'first_volume':
        payload['volume_id'] = 'volume-1'
    elif condition == 'unknown_volume':
        payload['volume_id'] = 'no-such-volume'
    elif condition == 'wrong_version':
        payload['expected_version'] = 0
    response = client.post('/api/volume-expansion-jobs', json=payload)
    assert 400 <= response.status_code < 500, response.text
    assert fake.calls == []


@pytest.mark.parametrize('count', [0, 21, True])
def test_invalid_batch_count_is_rejected_without_model_call(app_client, count):
    client, fake, _app = app_client
    book = planned_book(client)
    response = client.post('/api/volume-expansion-jobs', json=expansion_payload(book, count=count))
    assert response.status_code == 422
    assert fake.calls == []


def test_expansion_uses_confirmed_prefix_and_reviewed_memory_without_future_prose(app_client):
    client, fake, app = app_client
    book = planned_book(client)
    chapters = confirm_prose_through(client, app, book, 5)
    save_memory(client, memory_chapter(client, book), memory_document('PAST_MEMORY_FOR_EXPANSION', chapters[0]['content']))
    save_memory(client, memory_chapter(client, book, 4), memory_document('FUTURE_MEMORY_FOR_EXPANSION', chapters[4]['content']))
    fake.responses = [json.dumps(batch(4, 5))]
    result = wait_plan(client, start_expansion(client, book, count=2)['id'])
    assert result['status'] == 'completed'
    prompt = json.dumps(fake.calls[-1], ensure_ascii=False)
    assert all(f'AUTHOR_CONFIRMED_{number}' in prompt for number in (1, 2, 3))
    assert 'PAST_MEMORY_FOR_EXPANSION' in prompt
    assert 'AUTHOR_CONFIRMED_4' not in prompt and 'AUTHOR_CONFIRMED_5' not in prompt
    assert 'FUTURE_MEMORY_FOR_EXPANSION' not in prompt


@pytest.mark.parametrize('changed_basis', ['outline', 'plan', 'confirmed_prefix', 'confirmed_future', 'memory'])
def test_expansion_candidates_cannot_apply_after_any_frozen_source_changes(app_client, changed_basis):
    client, fake, app = app_client
    book = planned_book(client)
    sources = confirm_prose_through(client, app, book, 5)
    save_memory(client, memory_chapter(client, book), memory_document('ORIGINAL_EXPANSION_MEMORY', sources[0]['content']))
    before = plan_state(client, book)
    fake.responses, fake.block = [json.dumps(batch(4, 5))], True
    job = start_expansion(client, book, count=2)
    assert fake.started.wait(2)
    if changed_basis == 'outline':
        assert client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '新总纲安排', 'expected_hash': book['idea_hash']}).status_code == 200
    elif changed_basis == 'plan':
        changed = copy.deepcopy(before['document'])
        changed['volumes'][1]['summary'] = '作者手改的第二卷方向'
        assert save_plan(client, book, changed, 1).status_code == 200
    elif changed_basis in ('confirmed_prefix', 'confirmed_future'):
        index = 0 if changed_basis == 'confirmed_prefix' else 4
        save_and_confirm(client, chapter(client, book, index), '作者重新确认的剧情事实。')
    else:
        save_memory(client, memory_chapter(client, book), memory_document('UPDATED_EXPANSION_MEMORY', sources[0]['content']))
    current = plan_state(client, book)
    fake.release.set()
    result = wait_plan(client, job['id'])
    assert result['status'] == 'completed' and not result['applied'] and result['candidate_id']
    assert plan_state(client, book)['document'] == current['document']
    rejected = client.post('/api/planning-candidates/' + result['candidate_id'] + '/apply', json={'expected_version': current['version']})
    assert rejected.status_code == 409
    assert plan_state(client, book)['document'] == current['document']


def test_adopted_and_confirmed_expanded_route_guides_correct_prose_chapter(app_client):
    client, fake, app = app_client
    book = planned_book(client)
    confirm_prose_through(client, app, book, 3)
    proposed = batch(4, 5)
    proposed['chapters'][0]['goal'] = 'AUTHOR_ADOPTED_CHAPTER_FOUR_GOAL'
    proposed['chapters'][1]['summary'] = 'FUTURE_CHAPTER_FIVE_SECRET'
    fake.responses = [json.dumps(proposed), '第四章，林舟来到渡口。']
    result = wait_plan(client, start_expansion(client, book, count=2)['id'])
    adopted = apply_expansion(client, result, 1)
    assert adopted['confirmed_version'] == 1
    confirm_plan(client, book, adopted['version'])
    prose = wait_job(client, generate(client, book, 'next', chapter(client, book, 2)['id'])['id'])
    assert prose['status'] == 'completed' and prose['applied']
    prompt = json.dumps(fake.calls[-1])
    assert 'AUTHOR_ADOPTED_CHAPTER_FOUR_GOAL' in prompt and 'FUTURE_CHAPTER_FIVE_SECRET' not in prompt
    assert chapter(client, book, 3)['number'] == 4


def test_expansion_cancel_discards_late_batch_and_blocks_all_other_task_types(app_client):
    client, fake, app = app_client
    book = planned_book(client)
    confirm_prose_through(client, app, book, 1)
    item = chapter(client, book)
    before = plan_state(client, book)
    fake.responses, fake.block, fake.ignore_cancel = [json.dumps(batch(4, 5))], True, True
    job = start_expansion(client, book, count=2)
    assert fake.started.wait(2)
    attempts = [
        client.post('/api/planning-jobs', json={'work_id': book['id'], 'expected_version': 1}),
        client.post('/api/volume-expansion-jobs', json=expansion_payload(book, count=2)),
        client.post('/api/generations', json={'work_id': book['id'], 'operation': 'regenerate', 'chapter_id': item['id']}),
        client.post('/api/memory-jobs', json=extraction_payload(memory_chapter(client, book))),
        client.post('/api/rewrites', json=rewrite_payload(item)),
    ]
    assert all(response.status_code == 409 for response in attempts)
    assert client.post('/api/planning-jobs/' + job['id'] + '/cancel').json()['status'] == 'cancelled'
    fake.release.set()
    time.sleep(.05)
    after = plan_state(client, book)
    assert after['job']['status'] == 'cancelled' and after['candidate'] is None
    assert after['document'] == before['document'] and after['version'] == before['version']


def test_restart_keeps_expansion_metadata_and_does_not_retry_model(app_client):
    client, fake, _app = app_client
    book = planned_book(client)
    fake.responses = [json.dumps(batch(4, 5))]
    result = wait_plan(client, start_expansion(client, book, count=2)['id'])
    # An already complete task represents the persistent row of an interrupted run.
    with _app.state.db.connection(write=True) as conn:
        conn.execute("UPDATE planning_jobs SET status='running',candidate_id=NULL WHERE id=?", (result['id'],))
    _app.state.db.initialize()
    restored = client.get('/api/planning-jobs/' + result['id']).json()
    assert restored['status'] == 'interrupted' and restored['candidate_id'] is None
    assert restored['kind'] == 'volume_expansion'
    assert (restored['volume_id'], restored['range_start'], restored['range_end']) == ('volume-2', 4, 5)
    assert restored['instruction'] == '按照已经确认的剧情继续安排。'
    assert len(fake.calls) == 1


@pytest.mark.parametrize('asset', ['title', 'first_chapter', 'target_summary'])
def test_storage_rejects_a_valid_document_that_changes_more_than_the_requested_append(app_client, asset):
    client, fake, app = app_client
    book = planned_book(client)
    before = plan_state(client, book)
    pending = app.state.db.plans.begin_expansion(book['id'], 'volume-2', 1, 2)
    changed = copy.deepcopy(before['document'])
    changed['volumes'][1]['chapters'] = batch(4, 5)['chapters']
    if asset == 'title':
        changed['title'] = '意外替换的全书标题'
    elif asset == 'first_chapter':
        changed['volumes'][0]['chapters'][0]['summary'] = '意外改动已有章纲'
    else:
        changed['volumes'][1]['summary'] = '意外改动目标卷纲'
    validate_document(changed)  # Structurally valid, but outside this task's scope.
    with pytest.raises(ValidationError):
        app.state.db.plans.finish(pending['id'], changed)
    after = plan_state(client, book)
    assert after['document'] == before['document'] and after['candidate'] is None
    assert not fake.calls


def test_later_volume_accepts_contiguous_prefix_but_not_gaps_or_range_overflow():
    document = demo_document()
    document['volumes'][1]['chapters'] = [route(4), route(5)]
    assert validate_document(document)['volumes'][1]['chapters'] == document['volumes'][1]['chapters']
    for numbers in ([5], [4, 6], list(range(4, 14))):
        invalid = copy.deepcopy(document)
        invalid['volumes'][1]['chapters'] = [route(number) for number in numbers]
        with pytest.raises(ValidationError):
            validate_document(invalid)
