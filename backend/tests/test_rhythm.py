import pytest

from test_workflow import app_client, work


def read(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


def save_chapter(client, chapter, text):
    return read(client.patch(f"/api/chapters/{chapter['id']}", json={
        'content': text, 'expected_version': chapter['draft_version'],
    }))


def test_measurements_and_annotations_survive_restart_without_editing_manuscript(app_client):
    client, fake, app = app_client
    book = work(client)
    base = f"/api/works/{book['id']}"
    chapter = save_chapter(client, book['chapters'][0], '甲　😀\r\n乙，\ufeff')
    original = read(client.get(base))
    board = read(client.get(f'{base}/rhythm'))
    assert board['target_words'] == book['target_words']
    assert board['chapters'][0]['word_count'] == 4
    assert board['chapters'][0]['annotation'] is None

    payload = {'expected_version': 0, 'expected_draft_version': chapter['draft_version'],
               'conflict': 0, 'payoff': 'none', 'hook': None, 'climax': 'minor', 'note': '刻意放缓'}
    saved = read(client.put(f"{base}/rhythm/{chapter['id']}", json=payload))
    assert saved['annotation'] == {'version': 1, 'draft_version': chapter['draft_version'], 'conflict': 0,
                                   'payoff': 'none', 'hook': None, 'climax': 'minor', 'note': '刻意放缓'}
    app.state.db.initialize()
    assert read(client.get(f'{base}/rhythm'))['chapters'] == [saved]
    assert read(client.get(base)) == original
    assert not fake.calls


def test_both_annotation_and_chapter_versions_are_checked(app_client):
    client, _fake, _app = app_client
    book = work(client)
    base = f"/api/works/{book['id']}/rhythm"
    chapter = save_chapter(client, book['chapters'][0], '旧正文')
    path = f"{base}/{chapter['id']}"
    payload = {'expected_version': 0, 'expected_draft_version': chapter['draft_version'], 'conflict': 4, 'hook': 'crisis'}
    first = read(client.put(path, json=payload))
    assert read(client.put(path, json=payload | {'hook': 'none'}), 409)['code'] == 'RHYTHM_VERSION_CONFLICT'

    changed = save_chapter(client, chapter, '改成了新的正文。')
    assert read(client.put(path, json=payload | {'expected_version': 1}), 409)['code'] == 'RHYTHM_DRAFT_CHANGED'
    updated = read(client.get(base))['chapters'][0]
    assert updated['draft_version'] == changed['draft_version']
    assert updated['annotation'] == first['annotation']
    checked = read(client.put(path, json=payload | {'expected_version': 1, 'expected_draft_version': changed['draft_version']}))
    assert checked['annotation']['version'] == 2
    assert checked['annotation']['draft_version'] == checked['draft_version']


def test_empty_and_foreign_chapters_cannot_receive_annotations(app_client):
    client, _fake, _app = app_client
    first, second = work(client), work(client)
    original = first['chapters'][0]
    base = f"/api/works/{first['id']}/rhythm"
    payload = {'expected_version': 0, 'expected_draft_version': original['draft_version'], 'conflict': 3}
    assert read(client.put(f"{base}/{original['id']}", json=payload), 422)['code'] == 'EMPTY_CHAPTER'
    other = save_chapter(client, second['chapters'][0], '独立作品正文')
    assert read(client.put(f"{base}/{other['id']}", json=payload | {'expected_draft_version': other['draft_version']}), 404)['code'] == 'NOT_FOUND'
    assert [entry['id'] for entry in read(client.get(base))['chapters']] == [original['id']]


@pytest.mark.parametrize('field,value', [('conflict', True), ('conflict', 6), ('payoff', 'unknown'), ('note', '字' * 601)])
def test_invalid_markers_leave_saved_record_unchanged(app_client, field, value):
    client, _fake, _app = app_client
    book = work(client)
    chapter = save_chapter(client, book['chapters'][0], '正文')
    base = f"/api/works/{book['id']}/rhythm"
    path = f"{base}/{chapter['id']}"
    payload = {'expected_version': 0, 'expected_draft_version': chapter['draft_version'], 'conflict': 2}
    original = read(client.put(path, json=payload))
    read(client.put(path, json=payload | {'expected_version': 1, field: value}), 422)
    assert read(client.get(base))['chapters'][0] == original
