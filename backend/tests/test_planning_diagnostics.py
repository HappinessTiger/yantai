import json

from app.writing_packs import writing_pack
from test_planning import planning_client, plan_state, start_plan, wait_plan
from test_workflow import work


def test_invalid_plan_retains_response_and_safe_specific_issues(planning_client):
    client, fake, _app = planning_client
    raw = json.dumps({'title': 'PRIVATE_MODEL_TEXT', 'PRIVATE_UNKNOWN_FIELD': 'PRIVATE_RESPONSE_VALUE'})
    fake.responses = [raw]
    book = work(client)
    result = wait_plan(client, start_plan(client, book)['id'])
    assert result['status'] == 'failed' and result['candidate_id'] is None
    assert len(fake.calls) == 1  # No extra paid repair/retry call.
    for secret in ('PRIVATE_MODEL_TEXT', 'PRIVATE_UNKNOWN_FIELD', 'PRIVATE_RESPONSE_VALUE', 'not-a-real-key'):
        assert secret not in result['error']
    report = client.get('/api/planning-jobs/' + result['id'] + '/diagnostics').json()
    assert report['available'] and report['raw_output'] == raw
    assert any(item['code'] == 'missing' for item in report['issues'])
    serialized = json.dumps(report['issues'])
    assert 'PRIVATE_' not in serialized and 'not-a-real-key' not in serialized
    assert plan_state(client, book)['document'] is None


def test_syntax_error_report_has_location_and_keeps_existing_plan(planning_client):
    client, fake, _app = planning_client
    book = client.post('/api/works/demo').json()
    before = client.post('/api/works/' + book['id'] + '/plan/demo', json={'expected_version': 0}).json()
    fake.responses = ['{\n"title": }']
    result = wait_plan(client, start_plan(client, book, 1)['id'])
    report = client.get('/api/planning-jobs/' + result['id'] + '/diagnostics').json()
    assert report['issues'][0]['code'] == 'json_invalid'
    assert '2' in report['issues'][0]['message']
    after = plan_state(client, book)
    assert after['document'] == before['document'] and after['version'] == before['version']
    assert result['candidate_id'] is None


def test_legacy_failure_has_no_fabricated_report_and_cancel_wins(planning_client):
    client, _fake, app = planning_client
    book = work(client)
    storage = app.state.db.plans
    old = storage.begin_job(book['id'], 0, '', writing_pack(book['genre']))
    storage.terminate(old['id'], 'failed', 'Older generic failure')
    assert client.get('/api/planning-jobs/' + old['id'] + '/diagnostics').json() == {
        'available': False, 'issues': [], 'raw_output': None,
    }
    cancelled = storage.begin_job(book['id'], 0, '', writing_pack(book['genre']))
    storage.terminate(cancelled['id'], 'cancelled', 'Cancelled first')
    assert storage.fail_validation(cancelled['id'], '{}', [], 'Late validation failure') is False
    assert storage.job(cancelled['id'])['status'] == 'cancelled'
    assert not storage.diagnostics(cancelled['id'])['available']
    assert client.get('/api/planning-jobs/unknown/diagnostics').status_code == 404
