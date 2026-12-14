"""Selection rewriting must preserve prose outside the exact source range."""
import json
import time

import pytest

from app.planning_schema import demo_document
from test_memory import (
    append_confirmed, confirmed_book, extraction_payload, memory_chapter,
    memory_document, save_memory,
)
from test_workflow import app_client, chapter, generate, wait_job, work


def book_with_draft(client, text):
    book = work(client)
    item = book['chapters'][0]
    response = client.patch('/api/chapters/' + item['id'], json={'content': text, 'expected_version': item['draft_version']})
    assert response.status_code == 200, response.text
    return client.get('/api/works/' + book['id']).json()


def rewrite_payload(item, start=0, end=None, instruction='让这段对白更含蓄。'):
    end = len(item['content']) if end is None else end
    return {
        'chapter_id': item['id'], 'expected_version': item['draft_version'],
        'start': start, 'end': end, 'selected_text': item['content'][start:end], 'instruction': instruction,
    }


def start_rewrite(client, item, start=0, end=None, instruction='让这段对白更含蓄。'):
    response = client.post('/api/rewrites', json=rewrite_payload(item, start, end, instruction))
    assert response.status_code == 200, response.text
    return response.json()


def wait_rewrite(client, identity):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get('/api/rewrites/' + identity)
        assert response.status_code == 200, response.text
        result = response.json()
        if result['status'] not in ('queued', 'running'):
            return result
        time.sleep(.01)
    pytest.fail('Rewrite fake job did not terminate')


def apply_rewrite(client, job, version, replacement=None):
    payload = {'expected_version': version}
    if replacement is not None:
        payload['replacement'] = replacement
    return client.post('/api/rewrites/' + job['id'] + '/apply', json=payload)


def test_rewrite_replaces_only_second_matching_selection_with_unicode_and_blank_lines(app_client):
    client, fake, _app = app_client
    original = '前言😀\n\n重复句。\n连接段落。\n重复句。\n末尾。\n'
    book = book_with_draft(client, original)
    item = chapter(client, book)
    start = original.rindex('重复句。')
    end = start + len('重复句。')
    ai_text = '  雨停了。\n\n她说：好。\n'
    fake.responses = [ai_text]
    result = wait_rewrite(client, start_rewrite(client, item, start, end)['id'])
    assert result['status'] == 'completed' and result['can_apply'] and not result['applied']
    assert result['text'] == ai_text and result['start'] == start and result['end'] == end
    assert chapter(client, book)['content'] == original  # Completion is only a proposal.
    assert len(fake.calls) == 1  # No setup-generation call for local editing.
    restored_job = client.get('/api/chapters/' + item['id'] + '/rewrite').json()['job']
    assert restored_job['id'] == result['id'] and restored_job['text'] == ai_text
    replacement = '  作者审过的😀对白。\n\n她转过身。  '
    applied = apply_rewrite(client, result, item['draft_version'], replacement)
    assert applied.status_code == 200, applied.text
    expected = original[:start] + replacement + original[end:]
    assert applied.json()['content'] == expected
    assert expected.count('重复句。') == 1 and expected.startswith('前言😀\n\n重复句。')
    assert client.get('/api/rewrites/' + result['id']).json()['applied']
    assert not client.get('/api/rewrites/' + result['id']).json()['can_apply']
    assert apply_rewrite(client, result, applied.json()['draft_version']).status_code == 409
    revisions = client.get('/api/chapters/' + item['id'] + '/revisions').json()['revisions']
    assert revisions[0]['kind'] == 'partial_rewrite' and revisions[0]['content'] == expected
    assert any(revision['content'] == original for revision in revisions)


def test_selection_can_span_paragraphs_without_losing_surrounding_newlines(app_client):
    client, fake, _app = app_client
    original = '开头。\n第一段😀。\n\n第二段。\n结尾。'
    book = book_with_draft(client, original)
    item = chapter(client, book)
    start, end = original.index('第一段'), original.index('\n结尾')
    fake.responses = ['  新的第一段。\n\n新的第二段。\n']
    result = wait_rewrite(client, start_rewrite(client, item, start, end)['id'])
    applied = apply_rewrite(client, result, item['draft_version'])
    assert applied.status_code == 200, applied.text
    assert applied.json()['content'] == original[:start] + result['text'] + original[end:]


@pytest.mark.parametrize('change', [
    {'start': -1}, {'end': 999}, {'start': 2, 'end': 2, 'selected_text': ''},
    {'start': True}, {'end': 2.5}, {'expected_version': True},
    {'selected_text': '不是该选区的文字'}, {'instruction': '   '},
])
def test_invalid_selection_or_version_inputs_never_start_model(app_client, change):
    client, fake, _app = app_client
    book = book_with_draft(client, '首段😀。\n\n尾段。')
    item = chapter(client, book)
    payload = rewrite_payload(item, 0, 3) | change
    response = client.post('/api/rewrites', json=payload)
    assert 400 <= response.status_code < 500, response.text
    assert fake.calls == [] and chapter(client, book)['content'] == item['content']
    assert client.get('/api/chapters/' + item['id'] + '/rewrite').json()['job'] is None


def test_blank_or_oversized_selection_does_not_start_model(app_client):
    client, fake, _app = app_client
    text = '前。\n\n' + '字' * 6001
    book = book_with_draft(client, text)
    item = chapter(client, book)
    for start, end in ((2, 4), (4, len(text))):
        response = client.post('/api/rewrites', json=rewrite_payload(item, start, end))
        assert 400 <= response.status_code < 500
    assert fake.calls == []


def test_edit_during_rewrite_invalidates_completed_proposal(app_client):
    client, fake, _app = app_client
    book = book_with_draft(client, '原始前段。原始后段。')
    item = chapter(client, book)
    fake.responses, fake.block = ['模型替换段。'], True
    job = start_rewrite(client, item, 0, 6)
    assert fake.started.wait(2)
    updated = client.patch('/api/chapters/' + item['id'], json={
        'content': item['content'] + '作者追加一句。', 'expected_version': item['draft_version'],
    }).json()
    fake.release.set()
    result = wait_rewrite(client, job['id'])
    assert result['status'] == 'completed' and not result['can_apply']
    assert apply_rewrite(client, result, updated['draft_version']).status_code == 409
    assert chapter(client, book)['content'] == updated['content']


def test_restore_of_identical_source_still_invalidates_rewrite(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client, '将要改写的一段原文。')
    item = chapter(client, book)
    fake.responses = ['替换段落。']
    job = wait_rewrite(client, start_rewrite(client, item)['id'])
    restored = client.post('/api/chapters/' + item['id'] + '/restore', json={
        'revision_id': item['confirmed_revision_id'], 'expected_version': item['draft_version'],
    }).json()
    assert restored['content'] == item['content']
    assert not client.get('/api/rewrites/' + job['id']).json()['can_apply']
    assert apply_rewrite(client, job, restored['draft_version']).status_code == 409


def test_applied_rewrite_unconfirms_source_and_invalidates_related_memories(app_client):
    client, fake, app = app_client
    first_text, second_text = '林舟把钥匙藏在客栈。', '顾言仍在河边等候。'
    book = confirmed_book(client, first_text)
    append_confirmed(client, app, book, 2, second_text)
    save_memory(client, memory_chapter(client, book), memory_document('第一章状态', first_text))
    save_memory(client, memory_chapter(client, book, 1), memory_document('第二章状态', second_text))
    item = chapter(client, book)
    fake.responses = ['林舟把钥匙交给顾言。']
    job = wait_rewrite(client, start_rewrite(client, item)['id'])
    applied = apply_rewrite(client, job, item['draft_version'])
    assert applied.status_code == 200, applied.text
    assert applied.json()['has_unconfirmed_changes']
    assert applied.json()['confirmed_content'] == first_text
    assert not memory_chapter(client, book)['current']
    assert not memory_chapter(client, book, 1)['current']
    assert chapter(client, book, 1)['content'] == second_text


@pytest.mark.parametrize('changed_basis', ['outline', 'plan', 'memory'])
def test_context_changes_invalidate_rewrite_without_changing_selected_text(app_client, changed_basis):
    client, fake, app = app_client
    first_text, second_text = '旧钥匙仍在客栈。', '林舟停下脚步。'
    book = confirmed_book(client, first_text)
    item = append_confirmed(client, app, book, 2, second_text)
    save_memory(client, memory_chapter(client, book), memory_document('旧记忆', first_text))
    plan = demo_document()
    assert client.put('/api/works/' + book['id'] + '/plan', json={
        'document': plan, 'expected_version': 0, 'expected_idea_hash': book['idea_hash'],
    }).status_code == 200
    assert client.post('/api/works/' + book['id'] + '/plan/confirm', json={
        'expected_version': 1, 'expected_idea_hash': book['idea_hash'],
    }).status_code == 200
    fake.responses = ['另一段停步描写。']
    job = wait_rewrite(client, start_rewrite(client, item)['id'])
    if changed_basis == 'outline':
        changed = client.patch('/api/works/' + book['id'] + '/outline', json={'idea': '修改后的总纲', 'expected_hash': book['idea_hash']})
    elif changed_basis == 'plan':
        plan['premise'] = '作者重新安排的核心冲突'
        changed = client.put('/api/works/' + book['id'] + '/plan', json={
            'document': plan, 'expected_version': 1, 'expected_idea_hash': book['idea_hash'],
        })
    else:
        save_memory(client, memory_chapter(client, book), memory_document('作者修改过的记忆', first_text))
        changed = None
    if changed is not None:
        assert changed.status_code == 200, changed.text
    assert not client.get('/api/rewrites/' + job['id']).json()['can_apply']
    assert apply_rewrite(client, job, item['draft_version']).status_code == 409
    assert chapter(client, book, 1)['content'] == second_text


def test_rewrite_prompt_limits_surrounding_text_and_uses_one_model_call(app_client):
    client, fake, _app = app_client
    selection = 'SELECTED_DIALOGUE：他说，别来无恙。'
    before = 'OUTSIDE_BEFORE_WINDOW' + '前' * 1600
    after = '后' * 1600 + 'OUTSIDE_AFTER_WINDOW'
    book = book_with_draft(client, before + selection + after)
    item = chapter(client, book)
    fake.responses = ['好久不见。']
    job = wait_rewrite(client, start_rewrite(client, item, len(before), len(before) + len(selection))['id'])
    assert job['status'] == 'completed' and len(fake.calls) == 1
    prompt = json.dumps(fake.calls[0], ensure_ascii=False)
    assert selection in prompt
    assert 'OUTSIDE_BEFORE_WINDOW' not in prompt and 'OUTSIDE_AFTER_WINDOW' not in prompt
    assert '前' * 1501 not in prompt and '后' * 1501 not in prompt


def test_rewrite_uses_current_plan_and_only_preceding_approved_memories(app_client):
    client, fake, app = app_client
    first, target, future = '前章确认事实。', '当前章需要改写。', '未来章节的内容。'
    book = confirmed_book(client, first)
    item = append_confirmed(client, app, book, 2, target)
    append_confirmed(client, app, book, 3, future)
    for index, text, marker in ((0, first, 'PAST_APPROVED_MEMORY'), (1, target, 'TARGET_MEMORY_NOT_HISTORY'), (2, future, 'FUTURE_MEMORY_NOT_HISTORY')):
        save_memory(client, memory_chapter(client, book, index), memory_document(marker, text))
    plan = demo_document()
    plan['volumes'][0]['chapters'][1]['summary'] = 'CURRENT_CONFIRMED_PLAN'
    plan['volumes'][0]['chapters'][2]['summary'] = 'FUTURE_CHAPTER_PLAN_SECRET'
    assert client.put('/api/works/' + book['id'] + '/plan', json={
        'document': plan, 'expected_version': 0, 'expected_idea_hash': book['idea_hash'],
    }).status_code == 200
    assert client.post('/api/works/' + book['id'] + '/plan/confirm', json={
        'expected_version': 1, 'expected_idea_hash': book['idea_hash'],
    }).status_code == 200
    fake.responses = ['本章修改后的片段。']
    assert wait_rewrite(client, start_rewrite(client, item)['id'])['status'] == 'completed'
    prompt = json.dumps(fake.calls[-1])
    assert 'PAST_APPROVED_MEMORY' in prompt and 'CURRENT_CONFIRMED_PLAN' in prompt
    assert 'TARGET_MEMORY_NOT_HISTORY' not in prompt and 'FUTURE_MEMORY_NOT_HISTORY' not in prompt
    assert 'FUTURE_CHAPTER_PLAN_SECRET' not in prompt


def test_unconfirmed_plan_is_never_used_as_rewrite_context(app_client):
    client, fake, _app = app_client
    book = book_with_draft(client, '这段文字等待局部修改。')
    plan = demo_document()
    plan['world_rules'] = ['UNCONFIRMED_RULE_MUST_NOT_ENTER_REWRITE']
    assert client.put('/api/works/' + book['id'] + '/plan', json={
        'document': plan, 'expected_version': 0, 'expected_idea_hash': book['idea_hash'],
    }).status_code == 200
    fake.responses = ['修改后的片段。']
    response = client.post('/api/rewrites', json=rewrite_payload(chapter(client, book)))
    if response.status_code == 409:
        assert fake.calls == []  # Blocking until confirmation is also safe.
    else:
        assert response.status_code == 200, response.text
        assert wait_rewrite(client, response.json()['id'])['status'] == 'completed'
        assert 'UNCONFIRMED_RULE_MUST_NOT_ENTER_REWRITE' not in json.dumps(fake.calls[-1])


def test_rewrite_cancel_blocks_late_apply_and_locks_all_other_generators(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client, '完整的待修改原文。')
    item = chapter(client, book)
    fake.responses, fake.block, fake.ignore_cancel = ['迟到的替换内容。'], True, True
    job = start_rewrite(client, item)
    assert fake.started.wait(2)
    assert apply_rewrite(client, job, item['draft_version']).status_code == 409
    requests = [
        client.post('/api/generations', json={'work_id': book['id'], 'operation': 'regenerate', 'chapter_id': item['id']}),
        client.post('/api/planning-jobs', json={'work_id': book['id'], 'expected_version': 0}),
        client.post('/api/memory-jobs', json=extraction_payload(memory_chapter(client, book))),
        client.post('/api/rewrites', json=rewrite_payload(item)),
    ]
    assert all(response.status_code == 409 for response in requests)
    assert client.post('/api/rewrites/' + job['id'] + '/cancel').json()['status'] == 'cancelled'
    fake.release.set()
    time.sleep(.05)
    result = client.get('/api/rewrites/' + job['id']).json()
    assert result['status'] == 'cancelled' and not result['can_apply'] and not result['applied']
    assert apply_rewrite(client, result, item['draft_version']).status_code == 409
    assert chapter(client, book)['content'] == item['content']


def test_other_generation_job_blocks_rewrite_before_extra_model_call(app_client):
    client, fake, _app = app_client
    book = confirmed_book(client, '被作者确认过的原文。')
    item = chapter(client, book)
    fake.responses, fake.block = ['整章重生成草稿。'], True
    generation = generate(client, book, 'regenerate', item['id'])
    assert fake.started.wait(2)
    assert client.post('/api/rewrites', json=rewrite_payload(item)).status_code == 409
    assert len(fake.calls) == 1
    client.post('/api/jobs/' + generation['id'] + '/cancel')
    fake.release.set()


def test_failed_rewrite_cannot_apply_and_does_not_leak_exception_or_configuration(app_client, monkeypatch):
    client, fake, _app = app_client
    book = book_with_draft(client, '原文应保持完整。')
    item = chapter(client, book)

    async def fail(messages, on_text, max_tokens=0):
        fake.calls.append(messages)
        await on_text('尚未完成的片段')
        raise RuntimeError('PRIVATE_EXCEPTION_BODY private-test-secret')

    monkeypatch.setattr(fake, 'generate', fail)
    result = wait_rewrite(client, start_rewrite(client, item)['id'])
    assert result['status'] == 'failed' and not result['can_apply']
    public = json.dumps(result)
    assert 'PRIVATE_EXCEPTION_BODY' not in public and 'private-test-secret' not in public
    assert apply_rewrite(client, result, item['draft_version']).status_code == 409
    assert chapter(client, book)['content'] == item['content']
    assert len(fake.calls) == 1


@pytest.mark.parametrize('replacement', ['', '   \n', '字' * 12001])
def test_invalid_author_replacement_does_not_consume_candidate(app_client, replacement):
    client, fake, _app = app_client
    book = book_with_draft(client, '前段。选区。后段。')
    item = chapter(client, book)
    fake.responses = ['有效替换。']
    job = wait_rewrite(client, start_rewrite(client, item, 3, 6)['id'])
    rejected = apply_rewrite(client, job, item['draft_version'], replacement)
    assert 400 <= rejected.status_code < 500
    assert chapter(client, book)['content'] == item['content']
    assert client.get('/api/rewrites/' + job['id']).json()['can_apply']
    assert apply_rewrite(client, job, item['draft_version']).status_code == 200


def test_rewrite_cannot_grow_chapter_beyond_storage_limit(app_client):
    client, fake, _app = app_client
    original = '正文' * 100000
    book = book_with_draft(client, original)
    item = chapter(client, book)
    fake.responses = ['替']
    job = wait_rewrite(client, start_rewrite(client, item, 0, 2)['id'])
    rejected = apply_rewrite(client, job, item['draft_version'], '替换文本')
    assert 400 <= rejected.status_code < 500
    assert chapter(client, book)['content'] == original
    assert not client.get('/api/rewrites/' + job['id']).json()['applied']


def test_restart_interrupts_rewrite_and_preserves_source_and_latest_task(app_client):
    client, fake, app = app_client
    book = book_with_draft(client, '待修改的原段落。')
    item = chapter(client, book)
    fake.responses = ['已经生成但尚未采用的片段。']
    job = wait_rewrite(client, start_rewrite(client, item)['id'])
    with app.state.db.connection(write=True) as conn:
        conn.execute("UPDATE rewrite_jobs SET status='running' WHERE id=?", (job['id'],))
    app.state.db.initialize()
    latest = client.get('/api/chapters/' + item['id'] + '/rewrite').json()['job']
    assert latest['id'] == job['id'] and latest['status'] == 'interrupted' and not latest['can_apply']
    assert apply_rewrite(client, latest, item['draft_version']).status_code == 409
    assert chapter(client, book)['content'] == item['content']
    assert len(fake.calls) == 1
