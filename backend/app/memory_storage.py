"""Additive memory storage; proposals and accepted revisions never rewrite prose."""
from __future__ import annotations

import hashlib
import json
import re

from .database import DomainError, now, uid
from .memory_schema import validate_document


MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_revisions (
 chapter_id TEXT NOT NULL REFERENCES chapters(id), version INTEGER NOT NULL,
 document TEXT NOT NULL, source_revision_id TEXT NOT NULL REFERENCES revisions(id),
 basis_hash TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY(chapter_id,version)
);
CREATE TABLE IF NOT EXISTS chapter_memories (
 chapter_id TEXT PRIMARY KEY REFERENCES chapters(id), version INTEGER NOT NULL, updated_at TEXT NOT NULL,
 FOREIGN KEY(chapter_id,version) REFERENCES memory_revisions(chapter_id,version)
);
CREATE TABLE IF NOT EXISTS memory_jobs (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), chapter_id TEXT NOT NULL REFERENCES chapters(id),
 status TEXT NOT NULL, message TEXT NOT NULL, error TEXT, document TEXT,
 source_revision_id TEXT NOT NULL REFERENCES revisions(id), base_version INTEGER NOT NULL,
 basis_hash TEXT NOT NULL, reviewed INTEGER NOT NULL DEFAULT 0, input_json TEXT NOT NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_memory_job ON memory_jobs(work_id) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS memory_jobs_chapter ON memory_jobs(chapter_id,created_at);
"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _chapter_states(conn, work_id, before_number=None):
    """One ordered metadata read; a prefix hash makes every predecessor relevant."""
    sql = '''SELECT c.id,c.work_id,c.number,c.title,c.draft_version,c.confirmed_revision_id,c.confirmed_draft_version,
             r.id AS valid_revision_id,r.draft_version AS revision_draft_version
             FROM chapters c LEFT JOIN revisions r ON r.id=c.confirmed_revision_id AND r.chapter_id=c.id AND r.kind='confirmed'
             WHERE c.work_id=?'''
    params = [work_id]
    if before_number is not None:
        sql += ' AND c.number<?'
        params.append(before_number)
    sql += ' ORDER BY c.number,c.id'
    digest = hashlib.sha256((_json({'work_id': work_id}) + '\n').encode('utf-8'))
    ready, result = True, []
    for index, row in enumerate(conn.execute(sql, params)):
        chapter = dict(row)
        basis = {key: chapter[key] for key in ('id', 'number', 'draft_version', 'confirmed_revision_id', 'confirmed_draft_version')}
        digest.update((_json(basis) + '\n').encode('utf-8'))
        clean = bool(chapter['valid_revision_id'] and chapter['draft_version'] == chapter['confirmed_draft_version'] == chapter['revision_draft_version'])
        ready = ready and clean and chapter['number'] == index + 1
        result.append(chapter | {'source_ready': ready, 'has_unconfirmed_changes': not clean, 'basis_hash': digest.hexdigest(), 'basis': basis})
    return result


def _memory_rows(conn, work_id, before_number=None):
    sql = '''SELECT m.chapter_id,m.version,r.document,r.source_revision_id,r.basis_hash,r.created_at
             FROM chapter_memories m JOIN memory_revisions r ON r.chapter_id=m.chapter_id AND r.version=m.version
             JOIN chapters c ON c.id=m.chapter_id WHERE c.work_id=?'''
    params = [work_id]
    if before_number is not None:
        sql += ' AND c.number<?'
        params.append(before_number)
    return {row['chapter_id']: dict(row) for row in conn.execute(sql, params)}


def _is_current(chapter, memory):
    return bool(memory and chapter['source_ready'] and memory['source_revision_id'] == chapter['confirmed_revision_id'] and memory['basis_hash'] == chapter['basis_hash'])


def _signature(chapters, memories):
    values = [{'chapter_id': chapter['id'], 'number': chapter['number'], 'version': memories.get(chapter['id'], {}).get('version', 0),
               'current': _is_current(chapter, memories.get(chapter['id']))} for chapter in chapters]
    return hashlib.sha256(_json(values).encode('utf-8')).hexdigest()


def context_signature(conn, work_id, before_number):
    return _signature(_chapter_states(conn, work_id, before_number), _memory_rows(conn, work_id, before_number))


class MemoryStorage:
    def __init__(self, db):
        self.db = db

    def _source_state(self, conn, chapter_id):
        chapter = self.db.required(conn, 'chapters', chapter_id)
        states = _chapter_states(conn, chapter['work_id'], chapter['number'] + 1)
        return next(row for row in states if row['id'] == chapter_id), states

    @staticmethod
    def _version(conn, chapter_id):
        row = conn.execute('SELECT version FROM chapter_memories WHERE chapter_id=?', (chapter_id,)).fetchone()
        return row['version'] if row else 0

    def _public_job(self, conn, row, states=None, memories=None):
        row = dict(row)
        if states is None:
            states = {state['id']: state for state in _chapter_states(conn, row['work_id'])}
        if memories is None:
            memories = _memory_rows(conn, row['work_id'])
        chapter = states.get(row['chapter_id'])
        version = memories.get(row['chapter_id'], {}).get('version', 0)
        current = bool(chapter and _is_current(chapter, row) and version == row['base_version'])
        return {key: row[key] for key in ('id', 'work_id', 'chapter_id', 'status', 'message', 'error', 'source_revision_id', 'base_version', 'basis_hash')} | {
            'document': json.loads(row['document']) if row['document'] else None, 'current': current, 'reviewed': bool(row['reviewed']),
        }

    def state(self, work_id, conn=None):
        if conn is None:
            with self.db.connection() as connection:
                return self.state(work_id, connection)
        self.db.required(conn, 'works', work_id)
        chapters, memories = _chapter_states(conn, work_id), _memory_rows(conn, work_id)
        states = {chapter['id']: chapter for chapter in chapters}
        proposals = {}
        for row in conn.execute("SELECT * FROM memory_jobs WHERE work_id=? AND status='completed' AND reviewed=0 ORDER BY created_at DESC,rowid DESC", (work_id,)):
            if row['chapter_id'] not in proposals:
                proposals[row['chapter_id']] = self._public_job(conn, row, states, memories)
        latest = conn.execute('SELECT * FROM memory_jobs WHERE work_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1', (work_id,)).fetchone()
        result = []
        for chapter in chapters:
            memory = memories.get(chapter['id'])
            result.append({'chapter_id': chapter['id'], **{key: chapter[key] for key in ('number', 'title', 'confirmed_revision_id', 'has_unconfirmed_changes', 'source_ready', 'basis_hash')},
                           'memory_version': memory['version'] if memory else 0,
                           'document': json.loads(memory['document']) if memory else None,
                           'source_revision_id': memory['source_revision_id'] if memory else None,
                           'current': _is_current(chapter, memory), 'proposal': proposals.get(chapter['id'])})
        return {'work_id': work_id, 'chapters': result, 'latest_job': self._public_job(conn, latest, states, memories) if latest else None}

    def source(self, work_id, revision_id):
        with self.db.connection() as conn:
            self.db.required(conn, 'works', work_id)
            source = conn.execute('''SELECT r.id AS revision_id,r.chapter_id,c.number,r.title,r.content FROM revisions r
                                     JOIN chapters c ON c.id=r.chapter_id WHERE c.work_id=? AND r.id=? AND r.kind='confirmed' ''', (work_id, revision_id)).fetchone()
            if source is None:
                raise DomainError('NOT_FOUND', '此确认原文不存在或不属于当前作品。', 404)
            if len(source['content']) > 200000:
                raise DomainError('MEMORY_SOURCE_TOO_LONG', '确认原文超过 200000 字符，无法在记忆面板完整读取；原文没有被截断。', 422)
            chapter, _ = self._source_state(conn, source['chapter_id'])
            return dict(source) | {'current': bool(chapter['source_ready'] and chapter['confirmed_revision_id'] == revision_id)}

    def _check_source(self, conn, chapter_id, expected_version, revision_id, basis_hash):
        chapter, states = self._source_state(conn, chapter_id)
        if self._version(conn, chapter_id) != expected_version:
            raise DomainError('VERSION_CONFLICT', '章节记忆已有新版本，请保留修改并刷新比较。', 409)
        if not chapter['source_ready']:
            raise DomainError('MEMORY_SOURCE_NOT_READY', '请先保存并确认本章及所有前章的最新正文，再整理或保存记忆。', 409)
        if chapter['confirmed_revision_id'] != revision_id or chapter['basis_hash'] != basis_hash:
            raise DomainError('MEMORY_SOURCE_CHANGED', '本章或前章依据已变化，请核对最新确认原文后重新整理记忆。', 409)
        source = self.db.required(conn, 'revisions', revision_id)
        if source['chapter_id'] != chapter_id or source['kind'] != 'confirmed':
            raise DomainError('MEMORY_SOURCE_CHANGED', '记忆必须来自当前章节的最新确认原文。', 409)
        return chapter, states, source

    def begin_job(self, chapter_id, expected_version, expected_revision_id, expected_basis_hash):
        with self.db.connection(write=True) as conn:
            chapter, states, source = self._check_source(conn, chapter_id, expected_version, expected_revision_id, expected_basis_hash)
            self.db.ensure_no_active_job(conn, chapter['work_id'])
            if len(source['content']) > 30000:
                raise DomainError('MEMORY_SOURCE_TOO_LONG', '本章确认原文超过 30000 字符，模型整理需要完整原文；请在记忆面板手动整理，本次没有调用模型或截断原文。', 422)
            inputs = {'work_id': chapter['work_id'], 'chapter_id': chapter_id, 'number': chapter['number'], 'title': source['title'],
                      'content': source['content'], 'source_revision_id': source['id'], 'basis_hash': expected_basis_hash,
                      'base_version': expected_version, 'basis': [row['basis'] for row in states]}
            identity, stamp = uid(), now()
            conn.execute('''INSERT INTO memory_jobs(id,work_id,chapter_id,status,message,source_revision_id,base_version,basis_hash,input_json,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?)''', (identity, chapter['work_id'], chapter_id, 'queued', '记忆整理任务已排队。', source['id'], expected_version, expected_basis_hash, _json(inputs), stamp, stamp))
            conn.execute("UPDATE works SET source='ai',updated_at=? WHERE id=?", (stamp, chapter['work_id']))
            return self._public_job(conn, self.db.required(conn, 'memory_jobs', identity))

    def job(self, identity, public=True):
        with self.db.connection() as conn:
            row = self.db.required(conn, 'memory_jobs', identity)
            return self._public_job(conn, row) if public else row

    def progress(self, identity, message):
        with self.db.connection(write=True) as conn:
            changed = conn.execute("UPDATE memory_jobs SET status='running',message=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (message, now(), identity))
            return changed.rowcount == 1

    def terminate(self, identity, status, message):
        if status not in ('cancelled', 'failed', 'interrupted'):
            raise ValueError('Unsupported memory task terminal state')
        with self.db.connection(write=True) as conn:
            conn.execute("UPDATE memory_jobs SET status=?,message=?,error=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (status, message, message if status != 'cancelled' else None, now(), identity))
            return self._public_job(conn, self.db.required(conn, 'memory_jobs', identity))

    def finish(self, identity, document):
        with self.db.connection(write=True) as conn:
            job = self.db.required(conn, 'memory_jobs', identity)
            if job['status'] not in ('queued', 'running'):
                return False
            inputs = json.loads(job['input_json'])
            document = validate_document(document, inputs['content'])
            current = self._public_job(conn, job)['current']
            message = '记忆建议已整理，请核对摘要、条目及原文证据后保存；尚未加入正文生成资料。' if current else '记忆建议已生成，但本章、前章或已保存记忆发生变化；建议仅供查看，不能直接接受。'
            conn.execute("UPDATE memory_jobs SET status='completed',message=?,document=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (message, _json(document), now(), identity))
            return True

    def dismiss(self, identity):
        with self.db.connection(write=True) as conn:
            row = self.db.required(conn, 'memory_jobs', identity)
            if row['status'] != 'completed':
                raise DomainError('MEMORY_PROPOSAL_UNAVAILABLE', '只有已完成的记忆建议可以忽略。', 409)
            conn.execute('UPDATE memory_jobs SET reviewed=1,updated_at=? WHERE id=?', (now(), identity))
            return self._public_job(conn, self.db.required(conn, 'memory_jobs', identity))

    def save(self, chapter_id, document, expected_version, source_revision_id, expected_basis_hash, job_id=None):
        document = validate_document(document)
        with self.db.connection(write=True) as conn:
            chapter, _states, source = self._check_source(conn, chapter_id, expected_version, source_revision_id, expected_basis_hash)
            document = validate_document(document, source['content'])
            if job_id is not None:
                job = self.db.required(conn, 'memory_jobs', job_id)
                if job['chapter_id'] != chapter_id or job['work_id'] != chapter['work_id']:
                    raise DomainError('MEMORY_PROPOSAL_MISMATCH', '记忆建议不属于当前作品和章节。', 409)
                if job['status'] != 'completed' or job['reviewed'] or job['base_version'] != expected_version or job['source_revision_id'] != source_revision_id or job['basis_hash'] != expected_basis_hash:
                    raise DomainError('MEMORY_PROPOSAL_CHANGED', '记忆建议已处理或依据已变化，请保留修改并核对最新状态。', 409)
            version, stamp = expected_version + 1, now()
            conn.execute('INSERT INTO memory_revisions VALUES(?,?,?,?,?,?)', (chapter_id, version, _json(document), source_revision_id, expected_basis_hash, stamp))
            if expected_version:
                changed = conn.execute('UPDATE chapter_memories SET version=?,updated_at=? WHERE chapter_id=? AND version=?', (version, stamp, chapter_id, expected_version))
                if changed.rowcount != 1:
                    raise DomainError('VERSION_CONFLICT', '章节记忆在保存期间发生变化，请刷新后比较。', 409)
            else:
                conn.execute('INSERT INTO chapter_memories VALUES(?,?,?)', (chapter_id, version, stamp))
            if job_id is not None:
                conn.execute('UPDATE memory_jobs SET reviewed=1,updated_at=? WHERE id=?', (stamp, job_id))
            return self.state(chapter['work_id'], conn)


def _terms(text):
    text = str(text or '').lower()
    terms = set(re.findall(r'[a-z0-9_]{2,}', text))
    for run in re.findall(r'[\u3400-\u9fff]+', text):
        terms.update(run[index:index + 2] for index in range(len(run) - 1))
        if len(run) == 1:
            terms.add(run)
    return terms


def memory_context(conn, work_id, before_number, query):
    """Retrieve reviewed facts with provenance; order facts by source, not invented synthesis."""
    chapters, memories = _chapter_states(conn, work_id, before_number), _memory_rows(conn, work_id, before_number)
    current = [(chapter, memories[chapter['id']]) for chapter in chapters if _is_current(chapter, memories.get(chapter['id']))]
    signature = _signature(chapters, memories)
    stale = sum(bool(memories.get(chapter['id'])) and not _is_current(chapter, memories[chapter['id']]) for chapter in chapters)
    query_terms = _terms(query)
    candidates, all_entries = [], 0
    documents = {}
    latest_number = max((chapter['number'] for chapter, _memory in current), default=0)
    for chapter, memory in current:
        document = json.loads(memory['document'])
        documents[chapter['id']] = (chapter, memory, document)
        all_entries += len(document['entries'])
        recent = .1 * chapter['number'] / max(latest_number, 1)
        if document['summary'].strip():
            score = len(query_terms & _terms(document['summary'])) + recent
            candidates.append((score, chapter['number'], -1, chapter['id']))
        for index, entry in enumerate(document['entries']):
            text_terms = _terms(entry['subject'] + ' ' + entry['detail'] + ' ' + entry['evidence'])
            score = len(query_terms & text_terms) + recent
            candidates.append((score, chapter['number'], index, chapter['id']))
    candidates.sort(key=lambda row: (-row[0], -row[1], row[2]))
    selected, selected_indexes, accepted_entries = {}, {}, 0
    for _score, _number, index, chapter_id in candidates:
        if index >= 0 and accepted_entries >= 80:
            continue
        chapter, memory, document = documents[chapter_id]
        item = selected.get(chapter_id, {'chapter_number': chapter['number'], 'revision_id': memory['source_revision_id'], 'summary': '', 'entries': []})
        proposed = {**item, 'entries': list(item['entries'])}
        if index == -1:
            proposed['summary'] = document['summary']
        else:
            proposed['entries'].append(document['entries'][index])
        trial = dict(selected)
        trial[chapter_id] = proposed
        next_entry_count = accepted_entries + int(index >= 0)
        trial_context = {'signature': signature, 'items': list(trial.values()), 'available_chapters': len(current),
                         'selected_chapters': len(trial), 'omitted_entries': all_entries - next_entry_count, 'stale_chapters': stale}
        if len(json.dumps(trial_context, ensure_ascii=False)) > 12000:
            continue
        selected = trial
        if index >= 0:
            selected_indexes.setdefault(chapter_id, []).append(index)
        accepted_entries = next_entry_count
    for chapter_id, item in selected.items():
        source = documents[chapter_id][2]['entries']
        item['entries'] = [source[index] for index in sorted(selected_indexes.get(chapter_id, []))]
    items = sorted(selected.values(), key=lambda row: row['chapter_number'])
    return {'signature': signature, 'items': items, 'available_chapters': len(current), 'selected_chapters': len(items),
            'omitted_entries': all_entries - accepted_entries, 'stale_chapters': stale}
