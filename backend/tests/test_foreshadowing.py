import pytest

from test_workflow import app_client, work


def result(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def confirmed(client, chapter):
    return result(client.post(f"/api/chapters/{chapter['id']}/confirm", json={'expected_version': chapter['draft_version']}))


def save(client, chapter, content):
    return result(client.patch(f"/api/chapters/{chapter['id']}", json={
        'expected_version': chapter['draft_version'], 'content': content,
    }))


def add(client, endpoint, **fields):
    board = result(client.post(endpoint, json={'title': '玉佩之谜', 'kind': 'mystery'} | fields), 201)
    entry = next(item for item in board['entries'] if item['id'] == board['selected_id'])
    return entry, f"{endpoint}/{entry['id']}"


def evidence(chapter, version, quote='玉佩', start=None):
    return {'chapter_id': chapter['id'], 'revision_id': chapter['confirmed_revision_id'],
            'expected_version': version, 'start': chapter['content'].rindex(quote) if start is None else start,
            'quote': quote}


def second_chapter(app, book, content=''):
    db = app.state.db
    with db.connection(write=True) as conn:
        return db._new_chapter(conn, book['id'], 2, content)


def test_plan_window_and_actual_progress_are_independent(app_client):
    client, model, app = app_client
    book = work(client)
    endpoint = f"/api/works/{book['id']}/foreshadowing"
    first = confirmed(client, save(client, book['chapters'][0], '他收好玉佩😀。'))
    second = second_chapter(app, book, '\u2003\n')
    entry, url = add(client, endpoint, due_start=1, due_end=1)
    assert entry['status'] == 'planned' and entry['timing'] == 'in_window'
    assert result(client.get(endpoint))['latest_chapter'] == 1

    second = save(client, second, '她认出了那枚玉佩。')
    current = result(client.get(endpoint))
    assert current['latest_chapter'] == 2
    assert current['entries'][0]['timing'] == 'overdue'
    assert current['entries'][0]['status'] == 'planned'
    assert [chapter['number'] for chapter in current['chapters']] == [1]

    planted = result(client.post(f'{url}/events', json=evidence(first, 1) | {'kind': 'planted'}), 201)['entries'][0]
    assert planted['status'] == 'planted' and planted['timing'] == 'overdue'
    second = confirmed(client, second)
    original = result(client.get(f"/api/works/{book['id']}"))
    resolved = result(client.post(f'{url}/events', json=evidence(second, 2) | {'kind': 'resolved'}), 201)['entries'][0]
    assert resolved['status'] == 'resolved' and resolved['timing'] == 'none'
    assert [event['chapter_number'] for event in resolved['events']] == [1, 2]
    assert resolved == result(client.get(endpoint))['entries'][0]
    assert result(client.get(f"/api/works/{book['id']}")) == original
    app.state.db.initialize()
    assert result(client.get(endpoint))['entries'][0] == resolved
    assert not model.calls


def test_frozen_source_survives_edits_and_can_be_rechecked(app_client):
    client, _model, _app = app_client
    book = work(client)
    endpoint = f"/api/works/{book['id']}/foreshadowing"
    first = confirmed(client, save(client, book['chapters'][0], '玉佩\r\n😀第二枚玉佩'))
    _entry, url = add(client, endpoint)
    planted = result(client.post(f'{url}/events', json=evidence(first, 1) | {'kind': 'planted'}), 201)['entries'][0]
    event = planted['events'][0]
    event_url = f"{url}/events/{event['id']}"
    frozen = result(client.get(f'{event_url}/source'))
    assert frozen['content'][frozen['start']:frozen['end']] == '玉佩' and frozen['start'] == 8
    revised = save(client, first, '这里改成第二枚碎玉。')

    stale = result(client.get(endpoint))['entries'][0]
    assert stale['needs_review'] and not stale['events'][0]['current']
    assert result(client.get(f'{event_url}/source')) == frozen
    old_source_url = f"{endpoint}/sources/{first['id']}?revision_id={first['confirmed_revision_id']}"
    assert result(client.get(old_source_url), 409)['code'] == 'THREAD_SOURCE_CHANGED'
    assert result(client.post(f'{url}/events', json=evidence(first, 2) | {'kind': 'advanced'}), 409)['code'] == 'THREAD_REVIEW_REQUIRED'

    revised = confirmed(client, revised)
    fixed = result(client.put(event_url, json=evidence(revised, 2, '碎玉')))['entries'][0]
    assert not fixed['needs_review'] and fixed['events'][0]['current']
    assert result(client.get(f'{event_url}/source'))['revision_id'] == revised['confirmed_revision_id']
    assert frozen['revision_id'] != revised['confirmed_revision_id']


@pytest.mark.parametrize('violation', ['foreign', 'fake_quote', 'wrong_step', 'wrong_version', 'chapter_order'])
def test_invalid_event_does_not_change_ledger(app_client, violation):
    client, _model, app = app_client
    book = work(client)
    endpoint = f"/api/works/{book['id']}/foreshadowing"
    first = confirmed(client, save(client, book['chapters'][0], '玉佩'))
    second = confirmed(client, second_chapter(app, book, '玉佩'))
    _entry, url = add(client, endpoint)
    if violation == 'chapter_order':
        result(client.post(f'{url}/events', json=evidence(second, 1) | {'kind': 'planted'}), 201)
    state = result(client.get(endpoint))
    payload = evidence(first, 1) | {'kind': 'planted'}
    codes = {'foreign': (404, 'NOT_FOUND'), 'fake_quote': (422, 'INVALID_THREAD_EVIDENCE'),
             'wrong_step': (409, 'INVALID_THREAD_TRANSITION'), 'wrong_version': (409, 'VERSION_CONFLICT'),
             'chapter_order': (422, 'INVALID_THREAD_ORDER')}
    if violation == 'foreign':
        other = work(client)
        foreign = confirmed(client, save(client, other['chapters'][0], '玉佩'))
        payload.update(evidence(foreign, 1))
        assert result(client.get(f"/api/works/{other['id']}/foreshadowing"))['entries'] == []
    elif violation == 'fake_quote':
        payload['start'] += 1
    elif violation == 'wrong_step':
        payload['kind'] = 'resolved'
    elif violation == 'wrong_version':
        payload['expected_version'] = 2
    else:
        payload.update(kind='advanced', expected_version=2)
    status, code = codes[violation]
    assert result(client.post(f'{url}/events', json=payload), status)['code'] == code
    assert result(client.get(endpoint)) == state


def test_only_selected_thread_includes_events_and_archive_preserves_them(app_client):
    client, _model, _app = app_client
    book = work(client)
    endpoint = f"/api/works/{book['id']}/foreshadowing"
    first = confirmed(client, save(client, book['chapters'][0], '玉佩'))
    entry, url = add(client, endpoint)
    record = result(client.post(f'{url}/events', json=evidence(first, 1) | {'kind': 'planted'}), 201)['entries'][0]['events'][0]
    other, _ = add(client, endpoint, title='山门誓言')
    board = result(client.get(endpoint))
    assert board['selected_id'] == other['id']
    assert next(item for item in board['entries'] if item['id'] == entry['id'])['events'] == []
    selected = result(client.get(endpoint, params={'selected_id': entry['id']}))
    current = next(item for item in selected['entries'] if item['id'] == entry['id'])
    assert current['events'] == [record]
    fields = {'title': entry['title'], 'kind': entry['kind'], 'archived': True, 'expected_version': 2}
    archived = result(client.put(url, json=fields))
    assert next(item for item in archived['entries'] if item['id'] == entry['id'])['events'] == [record]
    undo = f"{url}/events/{record['id']}/undo"
    assert result(client.post(undo, json={'expected_version': 3}), 409)['code'] == 'THREAD_ARCHIVED'
    result(client.put(url, json=fields | {'archived': False, 'expected_version': 3}))
    undone = result(client.post(undo, json={'expected_version': 4}))
    assert next(item for item in undone['entries'] if item['id'] == entry['id'])['status'] == 'planned'
