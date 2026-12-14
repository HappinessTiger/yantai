"""Literal, work-scoped search over saved writing material."""
from __future__ import annotations

from itertools import islice
import json
import re

from .database import DomainError, idea_hash
from .memory_storage import _chapter_states, _is_current, _memory_rows


PAGE_SIZE = 30


def _chapter_fields(conn, work_id, confirmed_only):
    if confirmed_only:
        rows = conn.execute('''
            SELECT c.id,c.number,c.draft_version,r.title,r.content,1 AS confirmed
            FROM chapters c JOIN revisions r ON r.id=c.confirmed_revision_id AND r.chapter_id=c.id
            WHERE c.work_id=? AND c.confirmed_draft_version=c.draft_version
                AND r.kind='confirmed' AND r.draft_version=c.draft_version ORDER BY c.number
        ''', (work_id,))
    else:
        rows = conn.execute('''
            SELECT id,number,draft_version,title,content,
                   confirmed_revision_id IS NOT NULL AND confirmed_draft_version=draft_version AS confirmed
            FROM chapters WHERE work_id=? ORDER BY number
        ''', (work_id,))
    for chapter in rows:
        source = {'kind': 'manuscript', 'target_id': chapter['id'], 'number': chapter['number'],
                  'title': chapter['title'], 'version': chapter['draft_version'],
                  'status': '已确认' if chapter['confirmed'] else '待审稿'}
        yield source | {'field': '标题', 'target_field': 'title'}, chapter['title']
        yield source | {'field': '正文', 'target_field': 'content'}, chapter['content']


def _plan_fields(conn, db, work):
    yield {'kind': 'outline', 'title': '故事总纲', 'field': '总纲', 'status': '已保存'}, work['idea']
    plan = db.plans.row(conn, work['id'])
    if not plan:
        return
    document = json.loads(plan['document'])
    if plan['source_idea_hash'] != idea_hash(work['idea']):
        status = '规划待更新'
    else:
        status = '已确认规划' if plan['version'] == plan['confirmed_version'] else '规划待确认'
    source = {'kind': 'outline', 'status': status}
    yield source | {'title': document['title'], 'field': '规划标题'}, document['title']
    yield source | {'title': document['title'], 'field': '故事主线'}, document['premise']
    for rule in document['world_rules']:
        yield source | {'title': document['title'], 'field': '世界规则'}, rule
    for person in document['characters']:
        entry = source | {'title': person['name']}
        for key, label in [('name', '人物名称'), ('personality', '人物性格'), ('goal', '人物目标')]:
            yield entry | {'field': label}, person[key]
    for region in document['regions']:
        entry = source | {'title': region['name']}
        yield entry | {'field': f"地图 · {region['kind']}名"}, region['name']
        yield entry | {'field': '区域说明'}, region['description']
        for landmark in region['landmarks']:
            yield entry | {'field': '主要地点'}, landmark
    for volume in document['volumes']:
        yield source | {'title': volume['title'], 'field': '卷名'}, volume['title']
        yield source | {'title': volume['title'], 'field': '卷纲'}, volume['summary']
        for chapter in volume['chapters']:
            entry = source | {'title': chapter['title'], 'number': chapter['number']}
            for key, label in [('title', '章纲标题'), ('summary', '章纲'), ('goal', '章纲目标')]:
                yield entry | {'field': label}, chapter[key]


def _constraint_fields(conn, db, work_id):
    for entry in db.constraints.state(work_id, conn)['entries']:
        source = {'kind': 'constraints', 'target_id': entry['id'], 'title': entry['title'],
                  'status': '已启用' if entry['enabled'] else '已停用'}
        yield source | {'field': '设定标题'}, entry['title']
        yield source | {'field': '关键设定'}, entry['content']


def _memory_fields(conn, work_id):
    memories = _memory_rows(conn, work_id)
    if not memories:
        return
    for chapter in _chapter_states(conn, work_id):
        memory = memories.get(chapter['id'])
        if not _is_current(chapter, memory):
            continue
        document = json.loads(memory['document'])
        source = {'kind': 'memory', 'target_id': chapter['id'], 'number': chapter['number'],
                  'title': chapter['title'], 'status': '已审核'}
        yield source | {'field': '章节记忆摘要'}, document['summary']
        for entry in document['entries']:
            item = source | {'title': entry['subject']}
            yield item | {'field': '记忆主体'}, entry['subject']
            yield item | {'field': '记忆内容'}, entry['detail']
            yield item | {'field': '记忆引文'}, entry['evidence']


def _thread_fields(conn, work_id):
    for row in conn.execute('''SELECT id,title,detail,archived FROM story_threads
                               WHERE work_id=? ORDER BY created_at DESC,id''', (work_id,)):
        source = {'kind': 'foreshadowing', 'target_id': row['id'], 'title': row['title'],
                  'status': '已归档' if row['archived'] else '台账'}
        yield source | {'field': '线索标题'}, row['title']
        yield source | {'field': '回收计划'}, row['detail']
    for row in conn.execute('''
        SELECT t.id,t.title,t.archived,e.quote,e.note,c.number,
               (c.confirmed_revision_id IS e.revision_id AND c.confirmed_draft_version IS c.draft_version) AS current
        FROM story_threads t JOIN story_thread_events e ON e.thread_id=t.id
        JOIN chapters c ON c.id=e.chapter_id WHERE t.work_id=?
        ORDER BY t.created_at DESC,t.id,e.sequence
    ''', (work_id,)):
        if row['archived']:
            status = '已归档' if row['current'] else '已归档 · 出处待复核'
        else:
            status = '实际进展' if row['current'] else '出处待复核'
        source = {'kind': 'foreshadowing', 'target_id': row['id'], 'title': row['title'],
                  'number': row['number'], 'status': status}
        yield source | {'field': '进展备注'}, row['note']
        yield source | {'field': '进展引文'}, row['quote']


def _fields(conn, db, work, category, confirmed_only):
    work_id = work['id']
    if category in ('all', 'manuscript'):
        yield from _chapter_fields(conn, work_id, confirmed_only)
    if category in ('all', 'outline'):
        yield from _plan_fields(conn, db, work)
    if category in ('all', 'constraints'):
        yield from _constraint_fields(conn, db, work_id)
    if category in ('all', 'memory'):
        yield from _memory_fields(conn, work_id)
    if category in ('all', 'foreshadowing'):
        yield from _thread_fields(conn, work_id)


def _matches(pattern, fields):
    for source, value in fields:
        for match in pattern.finditer(value):
            yield source, value, match


def search_work(db, work_id, query, category, confirmed_only, offset):
    query = query.strip()
    if not query:
        raise DomainError('EMPTY_SEARCH', '请输入要查找的名称或原文片段。', 422)
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    with db.connection() as conn:
        conn.execute('BEGIN')
        work = db.required(conn, 'works', work_id)
        matches = _matches(pattern, _fields(conn, db, work, category, confirmed_only))
        results = []
        for source, value, match in islice(matches, offset, offset + PAGE_SIZE + 1):
            start, end = match.span()
            results.append(source | {
                'start': start, 'end': end, 'match': match.group(),
                'before': ('…' if start > 60 else '') + value[max(0, start - 60):start],
                'after': value[end:end + 90] + ('…' if len(value) > end + 90 else ''),
            })
        return {'work_id': work_id, 'query': query, 'category': category, 'confirmed_only': confirmed_only,
                'results': results[:PAGE_SIZE], 'next_offset': offset + PAGE_SIZE if len(results) > PAGE_SIZE else None}
