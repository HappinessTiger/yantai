from app.planning_schema import demo_document
from test_memory import SOURCE, confirmed_book, memory_chapter, memory_document, save_memory
from test_planning import save_plan
from test_workflow import app_client, work


def find(client, book, text, **params):
    response = client.get(f"/api/works/{book['id']}/search", params={'q': text} | params)
    assert response.status_code == 200, response.text
    return response.json()


def save(client, chapter, **changes):
    response = client.patch(f"/api/chapters/{chapter['id']}", json={'expected_version': chapter['draft_version']} | changes)
    assert response.status_code == 200, response.text
    return response.json()


def test_literal_search_keeps_repeated_unicode_positions_and_work_boundary(app_client):
    client, model, app = app_client
    app.state.db.save_settings({'api_key': ''})
    book, other = work(client), work(client)
    text = '😀林舟到青溪。\n甲A+B[乙]。\n林舟再次折返。'
    saved = save(client, book['chapters'][0], content=text, title='林舟归来')
    foreign = save(client, other['chapters'][0], content='林舟只在另外一本书出现。')
    endpoint = f"/api/works/{book['id']}/chapters"

    hits = find(client, book, '林舟', category='manuscript')['results']
    assert [hit['target_field'] for hit in hits] == ['title', 'content', 'content']
    ranges = [(hit['start'], hit['end']) for hit in hits[1:]]
    assert ranges == [(text.index('林舟'), text.index('林舟') + 2), (text.rindex('林舟'), text.rindex('林舟') + 2)]
    assert all(hit['target_id'] == saved['id'] and hit['version'] == saved['draft_version'] for hit in hits)
    assert all(text[hit['start']:hit['end']] == hit['match'] for hit in hits[1:])
    assert find(client, book, ' a+b[乙] ')['results'][0]['match'] == 'A+B[乙]'
    assert not find(client, book, '另外一本')['results']
    assert client.get(f"{endpoint}/{foreign['id']}").status_code == 404
    assert client.get(f"{endpoint}/{saved['id']}").json() == saved
    assert not model.calls


def test_default_search_uses_saved_draft_and_excludes_outdated_memory(app_client):
    client, _model, _app = app_client
    book = confirmed_book(client)
    chapter = book['chapters'][0]
    save_memory(client, memory_chapter(client, book), memory_document('守门人知道钥匙归属。'))
    assert find(client, book, '青溪', category='manuscript', confirmed_only=True)['results'][0]['status'] == '已确认'
    assert find(client, book, '守门人', category='memory')['results'][0]['target_id'] == chapter['id']

    current = save(client, chapter, content='林舟绕道去了白石县。')
    assert not find(client, book, '青溪', category='manuscript')['results']
    assert not find(client, book, '守门人', category='memory')['results']
    assert not find(client, book, '白石', category='manuscript', confirmed_only=True)['results']
    hit = find(client, book, '白石', category='manuscript')['results'][0]
    assert hit['version'] == current['draft_version'] and hit['status'] == '待审稿'


def test_sources_include_saved_plans_constraints_memory_and_threads(app_client):
    client, model, _app = app_client
    book = confirmed_book(client)
    save_memory(client, memory_chapter(client, book), memory_document())
    base = f"/api/works/{book['id']}"
    plan = demo_document()
    plan['characters'][0]['name'] = '林舟'
    assert save_plan(client, book, plan, 0).status_code == 200
    before = client.get(base).json()
    assert client.put(f'{base}/constraints', json={'expected_version': 0, 'entries': [
        {'id': 'lin', 'title': '人物底线', 'content': '林舟答应保密。', 'enabled': False},
    ]}).status_code == 200
    created = client.post(f'{base}/foreshadowing', json={'title': '林舟交出钥匙', 'kind': 'clue', 'archived': True})
    assert created.status_code == 201
    hits = find(client, book, '林舟')['results']
    assert {hit['kind'] for hit in hits} == {'manuscript', 'outline', 'constraints', 'memory', 'foreshadowing'}
    assert any(hit['field'] == '人物名称' and hit['status'] == '规划待确认' for hit in hits)
    assert any(hit.get('target_id') == 'lin' and hit['status'] == '已停用' for hit in hits)
    assert any(hit.get('target_id') == created.json()['selected_id'] and hit['status'] == '已归档' for hit in hits)
    assert any(hit['kind'] == 'memory' and hit['field'] == '记忆引文' and hit['match'] in SOURCE for hit in hits)
    assert client.get(base).json() == before
    assert not model.calls


def test_pagination_has_no_duplicate_positions_and_validates_input(app_client):
    client, _model, _app = app_client
    book = work(client)
    save(client, book['chapters'][0], content='玉佩。' * 35)
    first = find(client, book, '玉佩', category='manuscript')
    assert len(first['results']) == 30 and first['next_offset'] == 30
    second = find(client, book, '玉佩', category='manuscript', offset=first['next_offset'])
    assert len(second['results']) == 5 and second['next_offset'] is None
    assert [hit['start'] for hit in first['results'] + second['results']] == list(range(0, 105, 3))
    path = f"/api/works/{book['id']}/search"
    for params in ({'q': ' '}, {'q': '字' * 101}, {'q': '玉佩', 'offset': -1},
                   {'q': '玉佩', 'offset': 10**24}, {'q': '玉佩', 'category': 'bad'}):
        assert client.get(path, params=params).status_code == 422
