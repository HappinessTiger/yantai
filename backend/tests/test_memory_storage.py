"""Memory source validation and bounded retrieval, using isolated local SQLite only."""
import copy
import json

import pytest
from pydantic import ValidationError

from app.database import Database, DomainError
from app.memory_schema import parse_document, safe_validation_message, validate_document
from app.memory_storage import context_signature, memory_context


@pytest.fixture
def memory_book(tmp_path):
    db = Database(tmp_path / 'isolated-memory')
    db.initialize()
    book = db.create_work('记忆边界测试', content='玄铁钥匙藏在东城废井里，只有林知秋知道。')
    db.confirm(book['chapters'][0]['id'], 1)
    for number in range(2, 10):
        text = '未来章节的秘密不可提前泄露。' if number == 9 else f'第{number}日，众人沿官道赶路，夜晚在驿站休息。'
        with db.connection(write=True) as conn:
            chapter = db._new_chapter(conn, book['id'], number, text)
        db.confirm(chapter['id'], 1)
    return db, db.get_work(book['id'])


def entry(subject='人物', detail='保留已发生状态', evidence='原文证据。'):
    return {'kind': 'event', 'subject': subject, 'detail': detail, 'evidence': evidence}


def save_memory(db, book, chapter, document):
    state = next(item for item in db.memories.state(book['id'])['chapters'] if item['chapter_id'] == chapter['id'])
    return db.memories.save(chapter['id'], document, state['memory_version'], state['confirmed_revision_id'], state['basis_hash'])


def test_evidence_is_exact_contiguous_source_and_never_silently_trimmed():
    document = {'summary': '', 'entries': [entry(evidence='  原文\n证据。  ')]}
    source = '开头。  原文\n证据。  结尾。'
    parsed = parse_document('```json\n' + json.dumps(document, ensure_ascii=False) + '\n```', source)
    assert parsed['entries'][0]['evidence'] == document['entries'][0]['evidence']
    for evidence in ('原文证据。', '原文……证据。', '原文\n证据。已修改'):
        changed = copy.deepcopy(document)
        changed['entries'][0]['evidence'] = evidence
        with pytest.raises(DomainError) as caught:
            validate_document(changed, source)
        assert caught.value.code == 'MEMORY_EVIDENCE_INVALID'
    with pytest.raises(ValidationError):
        validate_document({'summary': '', 'entries': [entry(evidence=' \n ')]})
    assert validate_document({'summary': '摘要可由作者手动整理并审阅。', 'entries': []})['entries'] == []
    with pytest.raises(ValidationError):
        validate_document({'summary': ' \n ', 'entries': []})


def test_memory_validation_messages_are_specific_bounded_and_do_not_echo_input():
    secret = 'sk-sensitive-memory-validation'
    document = {'summary': 1, 'entries': [{'kind': secret, 'subject': None, 'detail': None, secret: secret}]}
    with pytest.raises(ValidationError) as caught:
        validate_document(document)
    message = safe_validation_message(caught.value)
    assert '摘要' in message and '第 1 条' in message and '类别' in message
    assert '其余问题' in message
    assert secret not in message and 'input' not in message
    with pytest.raises(json.JSONDecodeError) as syntax:
        parse_document('{\n"summary":}')
    assert '第 2 行' in safe_validation_message(syntax.value)
    assert '第 11 列' in safe_validation_message(syntax.value)
    assert secret not in safe_validation_message(ValueError(secret))


def test_retrieval_finds_related_old_fact_with_source_and_excludes_future_and_other_books(memory_book):
    db, book = memory_book
    for chapter in book['chapters']:
        evidence = chapter['confirmed_content']
        if chapter['number'] == 1:
            entries = [entry('林知秋的玄铁钥匙', '玄铁钥匙仍藏于东城废井，只有林知秋知晓位置。', evidence)]
        elif chapter['number'] == 9:
            entries = [entry('玄铁钥匙未来秘密', 'FUTURE_MEMORY_MUST_NOT_APPEAR', evidence)]
        else:
            entries = [entry('旅程状态', '普通旅途记录' * 95, evidence) for _ in range(32)]
        save_memory(db, book, chapter, {'summary': '本章行程摘要。', 'entries': entries})
    other = db.create_work('另一部作品', content='玄铁钥匙其实属于另一部小说。')
    db.confirm(other['chapters'][0]['id'], 1)
    other = db.get_work(other['id'])
    save_memory(db, other, other['chapters'][0], {'summary': 'OTHER_WORK_MEMORY_MUST_NOT_APPEAR', 'entries': []})
    with db.connection() as conn:
        result = memory_context(conn, book['id'], 9, '林知秋需要从东城废井找回玄铁钥匙')
        assert result['signature'] == context_signature(conn, book['id'], 9)
    first = next(item for item in result['items'] if item['chapter_number'] == 1)
    assert first['revision_id'] == book['chapters'][0]['confirmed_revision_id']
    assert first['entries'][0]['evidence'] == book['chapters'][0]['confirmed_content']
    assert all(item['chapter_number'] < 9 for item in result['items'])
    serialized = json.dumps(result, ensure_ascii=False)
    assert len(serialized) <= 12000
    assert 'FUTURE_MEMORY_MUST_NOT_APPEAR' not in serialized
    assert 'OTHER_WORK_MEMORY_MUST_NOT_APPEAR' not in serialized
    selected_entries = sum(len(item['entries']) for item in result['items'])
    assert result['available_chapters'] == 8
    assert result['selected_chapters'] == len(result['items'])
    assert result['omitted_entries'] == 1 + 7 * 32 - selected_entries
    assert result['omitted_entries'] > 0


def test_retrieval_keeps_duplicate_entries_counted_and_respects_eighty_entry_limit(memory_book):
    db, book = memory_book
    for chapter in book['chapters'][:4]:
        document = {'summary': '', 'entries': [entry('事件', '已发生', chapter['confirmed_content']) for _ in range(32)]}
        save_memory(db, book, chapter, document)
    with db.connection() as conn:
        result = memory_context(conn, book['id'], 5, '')
    included = sum(len(item['entries']) for item in result['items'])
    assert 0 < included <= 80
    assert included == 80  # The short repeated entries fit; the explicit entry cap wins.
    assert result['omitted_entries'] == 128 - included
    assert len(json.dumps(result, ensure_ascii=False)) <= 12000


def test_context_signature_tracks_all_prior_memory_versions_and_stale_prefix(memory_book):
    db, book = memory_book
    for chapter in book['chapters'][:4]:
        save_memory(db, book, chapter, {'summary': f'第{chapter["number"]}章已审核摘要', 'entries': []})
    with db.connection() as conn:
        before = context_signature(conn, book['id'], 5)
    save_memory(db, book, book['chapters'][0], {'summary': '作者重新审核了早期章节记忆', 'entries': []})
    with db.connection() as conn:
        after_save = context_signature(conn, book['id'], 5)
    assert before != after_save
    first = book['chapters'][0]
    db.save_chapter(first['id'], first['content'] + '\n原文已改，但尚未重新确认。', first['draft_version'])
    with db.connection() as conn:
        result = memory_context(conn, book['id'], 5, '')
    assert result['signature'] != after_save
    assert result['available_chapters'] == 0
    assert result['stale_chapters'] == 4
    assert result['items'] == []
    latest_first = db.get_chapter(first['id'])
    db.confirm(first['id'], latest_first['draft_version'])
    with db.connection() as conn:
        result = memory_context(conn, book['id'], 5, '')
    assert result['stale_chapters'] == 4  # Reconfirmation does not silently refresh old memories.


def test_invalid_evidence_is_atomic_and_frozen_job_source_is_complete(memory_book):
    db, book = memory_book
    chapter = book['chapters'][0]
    state = db.memories.state(book['id'])['chapters'][0]
    with pytest.raises(DomainError):
        db.memories.save(chapter['id'], {'summary': '', 'entries': [entry(evidence='虚构证据')]}, 0, state['confirmed_revision_id'], state['basis_hash'])
    with db.connection() as conn:
        assert conn.execute('SELECT count(*) FROM memory_revisions').fetchone()[0] == 0
    job = db.memories.begin_job(chapter['id'], 0, state['confirmed_revision_id'], state['basis_hash'])
    frozen = json.loads(db.memories.job(job['id'], public=False)['input_json'])
    assert frozen['content'] == chapter['confirmed_content']
    assert frozen['source_revision_id'] == state['confirmed_revision_id']
    assert frozen['basis'][0]['draft_version'] == chapter['draft_version']
    assert frozen['basis_hash'] == state['basis_hash']
    db.memories.terminate(job['id'], 'cancelled', '用户取消')
    assert not db.memories.finish(job['id'], {'summary': '迟到结果', 'entries': []})
    assert db.memories.state(book['id'])['chapters'][0]['proposal'] is None
