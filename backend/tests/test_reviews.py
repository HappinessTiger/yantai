"""Evidence-backed review proposals never alter prose or promote invented citations."""
import copy
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.database import Database
from app.main import create_app
from app.planning_schema import demo_document
from test_constraints import rule, save_constraints
from test_memory import (
    append_confirmed, confirmed_book, extraction_payload, memory_chapter,
    memory_document, save_and_confirm, save_memory,
)
from test_planning import confirm_plan, plan_state, save_plan
from test_rewrite import book_with_draft, rewrite_payload
from test_workflow import FakeModel, chapter, generate, wait_job


PRIOR = '前日😀，青霜剑已交给师妹。主角只带着一把木剑。'
TARGET = '晨光里😀，主角拔出青霜剑。\n\n他用青霜剑击退敌人。'


class ReviewFakeModel(FakeModel):
    async def generate(self, messages, on_text, max_tokens=0):
        # Select the actual supplied source ID; IDs are not part of fixture logic.
        try:
            request = json.loads(messages[-1]['content'])
            response = json.loads(self.responses[0])
            source = next(source for source in request['sources'] if source['kind'] == 'confirmed' and source['chapter_number'] == 1)
            for issue in response.get('issues', []):
                for citation in issue.get('citations', []):
                    if citation['source_id'] == 'SOURCE_FOR_PRIOR':
                        citation['source_id'] = source['id']
            self.responses[0] = json.dumps(response, ensure_ascii=False)
        except (ValueError, KeyError, IndexError, StopIteration, TypeError):
            pass  # Invalid-response tests must preserve their deliberately bad data.
        return await super().generate(messages, on_text, max_tokens)


@pytest.fixture
def app_client(tmp_path):
    fake = ReviewFakeModel()
    app = create_app(tmp_path / 'isolated', provider_factory=fake)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        response = client.put('/api/settings', json={
            'base_url': 'https://provider.invalid/v1', 'model': 'fake', 'api_key': 'private-test-secret',
        })
        assert response.status_code == 200
        yield client, fake, app


def review_report(target='主角拔出青霜剑。', category='conflict', citations=None):
    if citations is None:
        citations = [{'source_id': 'SOURCE_FOR_PRIOR', 'quote': '青霜剑已交给师妹。', 'occurrence': 1}] if category == 'conflict' else []
    return {'summary': '本次范围内发现一处需要作者核对的问题。', 'issues': [{
        'category': category, 'severity': 'high' if category == 'conflict' else 'low',
        'title': '核对青霜剑归属', 'explanation': '本章用剑与已确认前文记载可能不一致。',
        'suggestion': '核对是否发生交接，或调整本章使用的兵器。',
        'target': {'quote': target, 'occurrence': 1}, 'citations': citations,
    }]}


def review_book(client, app, prior=PRIOR, target=TARGET):
    book = confirmed_book(client, prior)
    with app.state.db.connection(write=True) as conn:
        item = app.state.db._new_chapter(conn, book['id'], 2)
    response = client.patch('/api/chapters/' + item['id'], json={'content': target, 'expected_version': item['draft_version']})
    assert response.status_code == 200, response.text
    return client.get('/api/works/' + book['id']).json(), response.json()


def review_payload(item, instruction='优先检查物品归属与人物认知。'):
    return {'chapter_id': item['id'], 'expected_version': item['draft_version'], 'instruction': instruction}


def start_review(client, item, instruction='优先检查物品归属与人物认知。'):
    response = client.post('/api/reviews', json=review_payload(item, instruction))
    assert response.status_code == 200, response.text
    return response.json()


def wait_review(client, identity):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get('/api/reviews/' + identity)
        assert response.status_code == 200, response.text
        result = response.json()
        if result['status'] not in ('queued', 'running'):
            return result
        time.sleep(.01)
    pytest.fail('Review fake job did not terminate')


def complete_review(client, fake, item, report=None):
    fake.responses = [json.dumps(review_report() if report is None else report, ensure_ascii=False)]
    result = wait_review(client, start_review(client, item)['id'])
    assert result['status'] == 'completed', result
    return result


def change_decision(client, job, issue, status='ignored', note='作者确认是刻意安排。', version=None):
    return client.patch(f"/api/reviews/{job['id']}/issues/{issue['id']}", json={
        'expected_version': job['decision_version'] if version is None else version, 'status': status, 'note': note,
    })


def test_review_single_call_returns_verified_evidence_without_changing_author_assets(app_client):
    client, fake, app = app_client
    book, target = review_book(client, app)
    saved_memory = save_memory(client, memory_chapter(client, book), memory_document('剑已交给师妹。', PRIOR))
    save_constraints(client, book)
    assert save_plan(client, book, demo_document(), 0).status_code == 200
    confirm_plan(client, book, 1)
    before_book = client.get('/api/works/' + book['id']).json()
    before_plan = plan_state(client, book)
    before_constraints = client.get('/api/works/' + book['id'] + '/constraints').json()
    before_revisions = client.get('/api/chapters/' + target['id'] + '/revisions').json()
    assert client.get('/api/chapters/' + target['id'] + '/review').json()['job'] is None
    result = complete_review(client, fake, target)
    assert result['current'] and result['report']['issues']
    assert len(fake.calls) == 1
    issue = result['report']['issues'][0]
    assert target['content'][issue['start']:issue['end']] == issue['quote']
    assert issue['start'] == TARGET.index('主角拔出青霜剑。')
    citation = issue['citations'][0]
    assert PRIOR[citation['start']:citation['end']] == citation['quote']
    assert result['scope'] and result['sources']
    assert client.get('/api/chapters/' + target['id'] + '/review').json()['job']['id'] == result['id']
    assert client.get('/api/works/' + book['id']).json()['chapters'] == before_book['chapters']
    assert client.get('/api/works/' + book['id'] + '/memory').json() == saved_memory
    assert plan_state(client, book) == before_plan
    assert client.get('/api/works/' + book['id'] + '/constraints').json() == before_constraints
    assert client.get('/api/chapters/' + target['id'] + '/revisions').json() == before_revisions
    assert 'private-test-secret' not in json.dumps(result, ensure_ascii=False)


def test_repeated_quotes_and_emoji_resolve_requested_occurrence_as_codepoints(app_client):
    client, fake, app = app_client
    prior = '😀青霜剑已交给师妹。再次强调：青霜剑已交给师妹。'
    target_text = '😀主角拔出青霜剑。\n\n回忆结束。主角拔出青霜剑。'
    _book, target = review_book(client, app, prior, target_text)
    report = review_report()
    report['issues'][0]['target']['occurrence'] = 2
    report['issues'][0]['citations'][0]['occurrence'] = 2
    result = complete_review(client, fake, target, report)
    issue = result['report']['issues'][0]
    assert issue['start'] == target_text.rindex('主角拔出青霜剑。')
    assert issue['end'] == issue['start'] + len('主角拔出青霜剑。')
    assert issue['citations'][0]['start'] == prior.rindex('青霜剑已交给师妹。')


@pytest.mark.parametrize('mutation', [
    'broken_json', 'extra_field', 'bad_category',
    'no_conflict_citation', 'invented_target', 'invented_citation', 'unknown_source',
    'target_occurrence_zero', 'target_occurrence_boolean',
    'target_occurrence_absent', 'citation_occurrence_absent',
    'overlong_quote', 'blank_title', 'too_many_issues', 'too_many_citations',
])
def test_invalid_model_report_fails_without_claiming_success_or_editing_prose(app_client, mutation):
    client, fake, app = app_client
    book, target = review_book(client, app)
    report = review_report()
    issue = report['issues'][0]
    if mutation == 'extra_field':
        report['passed'] = True
    elif mutation == 'bad_category':
        issue['category'] = 'certain_truth'
    elif mutation == 'no_conflict_citation':
        issue['citations'] = []
    elif mutation == 'invented_target':
        issue['target']['quote'] = '原稿里完全没有的句子。'
    elif mutation == 'invented_citation':
        issue['citations'][0]['quote'] = '模型编造的一段所谓前文。'
    elif mutation == 'unknown_source':
        issue['citations'][0]['source_id'] = 'foreign_work_source'
    elif mutation == 'target_occurrence_zero':
        issue['target']['occurrence'] = 0
    elif mutation == 'target_occurrence_boolean':
        issue['target']['occurrence'] = True
    elif mutation == 'target_occurrence_absent':
        issue['target']['occurrence'] = 2
    elif mutation == 'citation_occurrence_absent':
        issue['citations'][0]['occurrence'] = 2
    elif mutation == 'overlong_quote':
        issue['target']['quote'] = '字' * 1001
    elif mutation == 'blank_title':
        issue['title'] = '\n  '
    elif mutation == 'too_many_issues':
        report['issues'] = [copy.deepcopy(issue) for _ in range(21)]
    elif mutation == 'too_many_citations':
        issue['citations'] = [copy.deepcopy(issue['citations'][0]) for _ in range(5)]
    fake.responses = ['{"summary":' if mutation == 'broken_json' else json.dumps(report, ensure_ascii=False)]
    result = wait_review(client, start_review(client, target)['id'])
    assert result['status'] == 'failed' and result['report'] is None
    assert result['error'] and len(fake.calls) == 1
    assert chapter(client, book, 1)['content'] == TARGET


@pytest.mark.parametrize('category', ['question', 'style'])
def test_non_conflict_findings_may_have_no_source_citations(app_client, category):
    client, fake, _app = app_client
    book = book_with_draft(client, TARGET)
    result = complete_review(client, fake, book['chapters'][0], review_report(category=category))
    assert result['current'] and result['report']['issues'][0]['category'] == category
    assert result['report']['issues'][0]['citations'] == []


def test_empty_findings_are_valid_but_keep_actual_review_scope(app_client):
    client, fake, _app = app_client
    book = book_with_draft(client, TARGET)
    result = complete_review(client, fake, book['chapters'][0], {'summary': '', 'issues': []})
    assert result['status'] == 'completed' and result['report']['issues'] == []
    assert result['scope'] and result['sources']
    assert result['current'] and len(fake.calls) == 1


@pytest.mark.parametrize('change', ['target', 'history', 'constraints', 'outline', 'plan', 'memory'])
def test_source_updates_make_completed_review_stale_and_block_new_decisions(app_client, change):
    client, fake, app = app_client
    book, target = review_book(client, app)
    assert save_plan(client, book, demo_document(), 0).status_code == 200
    confirm_plan(client, book, 1)
    result = complete_review(client, fake, target)
    if change == 'target':
        response = client.patch('/api/chapters/' + target['id'], json={'content': TARGET + '作者新增一句。', 'expected_version': target['draft_version']})
        assert response.status_code == 200
    elif change == 'history':
        save_and_confirm(client, chapter(client, book), PRIOR + '补记一项前情。')
    elif change == 'constraints':
        save_constraints(client, book)
    elif change == 'outline':
        response = client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '修改故事总纲。', 'expected_hash': book['idea_hash']})
        assert response.status_code == 200
    elif change == 'plan':
        document = demo_document()
        document['volumes'][0]['chapters'][1]['goal'] = '修改本章的目标。'
        assert save_plan(client, book, document, 1).status_code == 200
    else:
        save_memory(client, memory_chapter(client, book), memory_document('剑已交给师妹。', PRIOR))
    stale = client.get('/api/reviews/' + result['id']).json()
    assert stale['status'] == 'completed' and not stale['current'] and stale['report'] == result['report']
    decision = change_decision(client, stale, stale['report']['issues'][0])
    assert decision.status_code == 409


def test_changes_during_review_preserve_report_as_stale_without_modifying_new_draft(app_client):
    client, fake, app = app_client
    book, target = review_book(client, app)
    fake.responses, fake.block = [json.dumps(review_report(), ensure_ascii=False)], True
    job = start_review(client, target)
    assert fake.started.wait(2)
    response = client.patch('/api/chapters/' + target['id'], json={'content': '作者刚刚保存的新正文。', 'expected_version': target['draft_version']})
    assert response.status_code == 200
    fake.release.set()
    result = wait_review(client, job['id'])
    assert result['status'] == 'completed' and not result['current']
    assert chapter(client, book, 1)['content'] == '作者刚刚保存的新正文。'


@pytest.mark.parametrize('payload_change', [
    {'expected_version': 999}, {'expected_version': True}, {'instruction': '字' * 2001}, {'chapter_id': 'missing'},
])
def test_invalid_review_request_never_calls_provider(app_client, payload_change):
    client, fake, _app = app_client
    book = book_with_draft(client, TARGET)
    response = client.post('/api/reviews', json=review_payload(book['chapters'][0]) | payload_change)
    assert 400 <= response.status_code < 500
    assert fake.calls == []
    assert client.get('/api/chapters/' + book['chapters'][0]['id'] + '/review').json()['job'] is None


@pytest.mark.parametrize('text', ['', '字' * 30001])
def test_empty_or_oversized_target_is_not_silently_truncated(app_client, text):
    client, fake, _app = app_client
    book = book_with_draft(client, text)
    response = client.post('/api/reviews', json=review_payload(book['chapters'][0]))
    assert 400 <= response.status_code < 500
    assert fake.calls == [] and chapter(client, book)['content'] == text


def test_cancel_wins_over_provider_that_ignores_cancellation(app_client):
    client, fake, app = app_client
    book, target = review_book(client, app)
    fake.responses = [json.dumps(review_report(), ensure_ascii=False)]
    fake.block, fake.ignore_cancel = True, True
    job = start_review(client, target)
    assert fake.started.wait(2)
    result = client.post('/api/reviews/' + job['id'] + '/cancel').json()
    assert result['status'] == 'cancelled'
    fake.release.set()
    time.sleep(.04)
    result = client.get('/api/reviews/' + job['id']).json()
    assert result['status'] == 'cancelled' and result['report'] is None
    assert chapter(client, book, 1)['content'] == TARGET


@pytest.mark.parametrize('task', ['prose', 'planning', 'memory', 'rewrite', 'review'])
def test_running_review_blocks_other_text_tasks_for_same_work(app_client, task):
    client, fake, app = app_client
    book, target = review_book(client, app)
    fake.responses, fake.block = [json.dumps(review_report(), ensure_ascii=False)], True
    job = start_review(client, target)
    assert fake.started.wait(2)
    if task == 'prose':
        path, payload = '/api/generations', {'work_id': book['id'], 'operation': 'regenerate', 'chapter_id': target['id']}
    elif task == 'planning':
        path, payload = '/api/planning-jobs', {'work_id': book['id'], 'expected_version': 0}
    elif task == 'memory':
        path, payload = '/api/memory-jobs', extraction_payload(memory_chapter(client, book))
    elif task == 'rewrite':
        path, payload = '/api/rewrites', rewrite_payload(target, 0, 4)
    else:
        path, payload = '/api/reviews', review_payload(target)
    response = client.post(path, json=payload)
    assert response.status_code == 409 and response.json()['code'] == 'GENERATION_RUNNING'
    assert len(fake.calls) == 1
    client.post('/api/reviews/' + job['id'] + '/cancel')
    fake.release.set()


def test_running_generation_blocks_review_and_other_work_remains_independent(app_client):
    client, fake, _app = app_client
    first = book_with_draft(client, TARGET)
    second = book_with_draft(client, TARGET)
    assert save_plan(client, first, demo_document(), 0).status_code == 200
    confirm_plan(client, first, 1)
    fake.responses, fake.block = ['新正文。', json.dumps(review_report(category='style'), ensure_ascii=False)], True
    job = generate(client, first, 'regenerate', first['chapters'][0]['id'])
    assert fake.started.wait(2)
    response = client.post('/api/reviews', json=review_payload(first['chapters'][0]))
    assert response.status_code == 409 and response.json()['code'] == 'GENERATION_RUNNING'
    independent = start_review(client, second['chapters'][0])
    fake.release.set()
    assert wait_job(client, job['id'])['status'] == 'completed'
    assert wait_review(client, independent['id'])['status'] == 'completed'


def test_conflict_cannot_use_same_target_span_as_its_only_evidence(app_client):
    client, fake, _app = app_client
    book = book_with_draft(client, TARGET)
    report = review_report(citations=[{'source_id': 'draft', 'quote': '主角拔出青霜剑。', 'occurrence': 1}])
    fake.responses = [json.dumps(report, ensure_ascii=False)]
    result = wait_review(client, start_review(client, book['chapters'][0])['id'])
    assert result['status'] == 'failed' and result['report'] is None
    assert len(fake.calls) == 1


def test_ignore_reopen_and_concurrent_decisions_use_independent_version(app_client):
    client, fake, app = app_client
    book, target = review_book(client, app)
    result = complete_review(client, fake, target)
    issue = result['report']['issues'][0]
    assert result['decision_version'] == 0 and issue['status'] == 'open' and issue['note'] == ''

    def decide(index):
        return change_decision(client, result, issue, note=f'作者{index}的备注。')

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(decide, [1, 2]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    accepted = next(response.json() for response in responses if response.status_code == 200)
    assert accepted['decision_version'] == 1 and accepted['report']['issues'][0]['status'] == 'ignored'
    assert client.get('/api/reviews/' + result['id']).json() == accepted
    reopened = change_decision(client, accepted, issue, status='open', note='').json()
    assert reopened['decision_version'] == 2
    assert reopened['report']['issues'][0]['status'] == 'open' and reopened['report']['issues'][0]['note'] == ''
    assert reopened['report']['issues'][0]['quote'] == issue['quote']
    assert reopened['sources'] == result['sources']
    assert chapter(client, book, 1) == target
    missing = change_decision(client, reopened, {'id': 'missing_issue'})
    assert missing.status_code == 404
    invalid = client.patch(f"/api/reviews/{result['id']}/issues/{issue['id']}", json={
        'expected_version': 2, 'status': 'fixed', 'note': '不能假装已经修改正文。',
    })
    assert invalid.status_code == 422
    assert client.get('/api/reviews/' + result['id']).json()['decision_version'] == 2


def test_new_review_does_not_inherit_previous_ignored_findings(app_client):
    client, fake, app = app_client
    _book, target = review_book(client, app)
    first = complete_review(client, fake, target)
    ignored = change_decision(client, first, first['report']['issues'][0]).json()
    assert ignored['report']['issues'][0]['status'] == 'ignored'
    second = complete_review(client, fake, target)
    assert second['id'] != first['id'] and second['decision_version'] == 0
    assert second['report']['issues'][0]['status'] == 'open' and second['report']['issues'][0]['note'] == ''
    assert client.get('/api/chapters/' + target['id'] + '/review').json()['job']['id'] == second['id']
    assert client.get('/api/reviews/' + first['id']).json()['report']['issues'][0]['status'] == 'ignored'


def test_sources_exclude_future_prose_dirty_history_stale_memory_disabled_rules_and_other_works(app_client):
    client, fake, app = app_client
    book, target = review_book(client, app)
    save_memory(client, memory_chapter(client, book), memory_document('STALE_MEMORY_MARKER：青霜剑已交给师妹。', PRIOR))
    first = chapter(client, book)
    dirty_prior = client.patch('/api/chapters/' + first['id'], json={
        'content': 'UNCONFIRMED_PRIOR_MARKER：作者修改了前文，还没确认。', 'expected_version': first['draft_version'],
    })
    assert dirty_prior.status_code == 200
    append_confirmed(client, app, book, 3, 'FUTURE_CONFIRMED_MARKER：下一章的事实。')
    foreign = confirmed_book(client, 'FOREIGN_WORK_MARKER：另一本小说。')
    save_constraints(client, foreign, [rule(content='FOREIGN_CONSTRAINT_MARKER')])
    save_constraints(client, book, [rule(content='ENABLED_CONSTRAINT_MARKER'), rule('off', 'DISABLED_CONSTRAINT_MARKER', False)])
    document = demo_document()
    document['volumes'][0]['chapters'][1]['goal'] = 'CURRENT_ROUTE_MARKER'
    document['volumes'][0]['chapters'][2]['summary'] = 'FUTURE_ROUTE_MARKER'
    assert save_plan(client, book, document, 0).status_code == 200
    confirm_plan(client, book, 1)
    result = complete_review(client, fake, target, review_report(category='style'))
    request = json.loads(fake.calls[-1][-1]['content'])
    text = json.dumps(request, ensure_ascii=False)
    assert 'ENABLED_CONSTRAINT_MARKER' in text and 'CURRENT_ROUTE_MARKER' in text
    for excluded in ('STALE_MEMORY_MARKER', 'UNCONFIRMED_PRIOR_MARKER', 'FUTURE_CONFIRMED_MARKER',
                     'FOREIGN_WORK_MARKER', 'FOREIGN_CONSTRAINT_MARKER', 'DISABLED_CONSTRAINT_MARKER', 'FUTURE_ROUTE_MARKER'):
        assert excluded not in text
    assert result['sources'] == request['sources']
    assert result['scope']['stale_chapters'] == 1 and result['scope']['memory_chapters'] == 0
    assert result['scope']['previous_chapters'] == []
    assert result['scope']['warnings']
    assert not any(source['kind'] == 'confirmed' for source in result['sources'])


def test_foreign_quote_cannot_be_validated_against_this_works_source_catalog(app_client):
    client, fake, app = app_client
    _book, target = review_book(client, app)
    foreign_text = '另一个世界里，主角一直持有青霜剑。'
    confirmed_book(client, foreign_text)
    report = review_report()
    report['issues'][0]['citations'][0]['quote'] = foreign_text
    fake.responses = [json.dumps(report, ensure_ascii=False)]
    result = wait_review(client, start_review(client, target)['id'])
    assert result['status'] == 'failed' and result['report'] is None
    assert foreign_text not in json.dumps(fake.calls[-1], ensure_ascii=False)


def test_restart_interrupts_persisted_review_without_automatic_provider_call(tmp_path):
    db = Database(tmp_path)
    db.initialize()
    book = db.create_work('重启中的审稿。', content=TARGET)
    target = book['chapters'][0]
    job = db.reviews.begin(target['id'], target['draft_version'], '')
    fake = FakeModel()
    with TestClient(create_app(tmp_path, provider_factory=fake), base_url='http://127.0.0.1') as client:
        result = client.get('/api/reviews/' + job['id']).json()
        assert result['status'] == 'interrupted' and result['report'] is None
        assert fake.calls == []
        assert chapter(client, book)['content'] == TARGET
