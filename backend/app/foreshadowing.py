"""Author-maintained story threads and their evidence in confirmed chapters."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .database import DomainError, now, uid


FORESHADOWING_SCHEMA = """
CREATE TABLE IF NOT EXISTS story_threads (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id),
 version INTEGER NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL,
 detail TEXT NOT NULL, priority TEXT NOT NULL, due_start INTEGER, due_end INTEGER,
 archived INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS story_threads_work ON story_threads(work_id,created_at);
CREATE TABLE IF NOT EXISTS story_thread_events (
 id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES story_threads(id),
 sequence INTEGER NOT NULL, kind TEXT NOT NULL, chapter_id TEXT NOT NULL REFERENCES chapters(id),
 revision_id TEXT NOT NULL REFERENCES revisions(id), start INTEGER NOT NULL, quote TEXT NOT NULL,
 note TEXT NOT NULL, UNIQUE(thread_id,sequence)
);
"""

EventKind = Literal['planted', 'advanced', 'resolved']
ChapterNumber = Annotated[int, Field(ge=1, le=100000)]


class ThreadPlan(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    kind: Literal['clue', 'mystery', 'promise', 'goal']
    detail: str = Field(default='', max_length=2000)
    priority: Literal['normal', 'high'] = 'normal'
    due_start: ChapterNumber | None = None
    due_end: ChapterNumber | None = None
    archived: bool = False

    @model_validator(mode='after')
    def check_window(self):
        if (self.due_start is None) != (self.due_end is None) or (
            self.due_start is not None and self.due_end is not None and self.due_start > self.due_end
        ):
            raise DomainError('INVALID_THREAD_WINDOW', '请同时填写回收起止章号，且起始章不晚于结束章。只计划一章时填写相同章号。', 422)
        return self


class ThreadUpdate(ThreadPlan):
    expected_version: int = Field(ge=1)


class ThreadEvidence(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_version: int = Field(ge=1)
    chapter_id: str = Field(min_length=1, max_length=100)
    revision_id: str = Field(min_length=1, max_length=100)
    start: int = Field(ge=0, le=200000)
    quote: str = Field(min_length=1, max_length=600)
    note: str = Field(default='', max_length=600)


class ThreadEventInput(ThreadEvidence):
    kind: EventKind


class ForeshadowingStorage:
    def __init__(self, db):
        self.db = db

    def _thread(self, conn, work_id, thread_id):
        thread = self.db.required(conn, 'story_threads', thread_id)
        if thread['work_id'] != work_id:
            raise DomainError('NOT_FOUND', '这条线索不在当前作品中。', 404)
        return thread

    @staticmethod
    def _check_version(thread, expected_version):
        if thread['version'] != expected_version:
            raise DomainError('VERSION_CONFLICT', '这条线索已在其他页面更新。请重新读取并核对，你的输入仍在。', 409)

    @staticmethod
    def _event_rows(conn, thread_id):
        return conn.execute('''
            SELECT e.*, c.number AS chapter_number, r.title AS source_title,
                   (c.confirmed_revision_id IS e.revision_id AND c.confirmed_draft_version IS c.draft_version) AS current
            FROM story_thread_events e
            JOIN chapters c ON c.id=e.chapter_id JOIN revisions r ON r.id=e.revision_id
            WHERE e.thread_id=? ORDER BY e.sequence
        ''', (thread_id,))

    def _state(self, conn, work_id, selected_id=None):
        self.db.required(conn, 'works', work_id)
        if selected_id is not None:
            self._thread(conn, work_id, selected_id)
        latest_chapter = next((row['number'] for row in conn.execute('''
            SELECT number,content FROM chapters WHERE work_id=? AND content<>'' ORDER BY number DESC
        ''', (work_id,)) if row['content'].strip()), 0)
        chapters = [dict(row) for row in conn.execute('''
            SELECT id,number,title,confirmed_revision_id AS revision_id FROM chapters
            WHERE work_id=? AND confirmed_revision_id IS NOT NULL AND confirmed_draft_version=draft_version
            ORDER BY number
        ''', (work_id,))]

        entries = []
        for row in conn.execute('''
            SELECT t.*, COALESCE((SELECT kind FROM story_thread_events WHERE thread_id=t.id
                                  ORDER BY sequence DESC LIMIT 1), 'planned') AS status,
                   EXISTS(SELECT 1 FROM story_thread_events e JOIN chapters c ON c.id=e.chapter_id
                          WHERE e.thread_id=t.id AND (c.confirmed_revision_id IS NOT e.revision_id
                                OR c.confirmed_draft_version IS NOT c.draft_version)) AS needs_review
            FROM story_threads t WHERE t.work_id=? ORDER BY t.created_at DESC,t.id
        ''', (work_id,)):
            entry = dict(row)
            needs_review = bool(entry['needs_review'])
            archived = bool(entry['archived'])
            timing = 'none'
            if not archived and (entry['status'] != 'resolved' or needs_review) and entry['due_end'] is not None:
                if latest_chapter > entry['due_end']:
                    timing = 'overdue'
                elif latest_chapter >= entry['due_start']:
                    timing = 'in_window'
                else:
                    timing = 'upcoming'
            entries.append(entry | {'archived': archived, 'timing': timing, 'needs_review': needs_review, 'events': []})
        selected = next((entry for entry in entries if
                         (entry['id'] == selected_id if selected_id is not None else not entry['archived'])), None)
        if selected:
            for row in self._event_rows(conn, selected['id']):
                event = dict(row)
                event.pop('thread_id')
                event['current'] = bool(event['current'])
                event['end'] = event['start'] + len(event['quote'])
                selected['events'].append(event)
        return {'work_id': work_id, 'latest_chapter': latest_chapter, 'chapters': chapters,
                'entries': entries, 'selected_id': selected['id'] if selected else ''}

    def state(self, work_id, selected_id):
        with self.db.connection() as conn:
            conn.execute('BEGIN')
            return self._state(conn, work_id, selected_id)

    def create(self, work_id, payload):
        with self.db.connection(write=True) as conn:
            self.db.required(conn, 'works', work_id)
            if conn.execute('SELECT count(*) FROM story_threads WHERE work_id=?', (work_id,)).fetchone()[0] >= 500:
                raise DomainError('THREAD_LIMIT', '单部作品最多保存 500 条线索。', 422)
            thread_id = uid()
            conn.execute('''INSERT INTO story_threads
                (id,work_id,version,title,kind,detail,priority,due_start,due_end,archived,created_at)
                VALUES (:id,:work_id,1,:title,:kind,:detail,:priority,:due_start,:due_end,:archived,:created_at)
            ''', payload.model_dump() | {'id': thread_id, 'work_id': work_id, 'created_at': now()})
            return self._state(conn, work_id, thread_id)

    def update(self, work_id, thread_id, payload):
        with self.db.connection(write=True) as conn:
            thread = self._thread(conn, work_id, thread_id)
            self._check_version(thread, payload.expected_version)
            conn.execute('''UPDATE story_threads SET title=:title,kind=:kind,detail=:detail,priority=:priority,
                            due_start=:due_start,due_end=:due_end,archived=:archived,version=version+1 WHERE id=:id
            ''', payload.model_dump() | {'id': thread_id})
            return self._state(conn, work_id, thread_id)

    def _confirmed_source(self, conn, work_id, chapter_id, revision_id):
        chapter = self.db.required(conn, 'chapters', chapter_id)
        if chapter['work_id'] != work_id:
            raise DomainError('NOT_FOUND', '来源章节不在当前作品中。', 404)
        if (chapter['confirmed_revision_id'] != revision_id
                or chapter['confirmed_draft_version'] != chapter['draft_version']):
            raise DomainError('THREAD_SOURCE_CHANGED', '来源章节已更新。请确认最新正文，再重新选择这段依据。', 409)
        revision = self.db.required(conn, 'revisions', revision_id)
        if (revision['chapter_id'] != chapter['id'] or revision['kind'] != 'confirmed'
                or revision['draft_version'] != chapter['draft_version']):
            raise DomainError('THREAD_SOURCE_CHANGED', '无法读取对应的确认稿。请重新读取台账。', 409)
        return chapter, revision

    def confirmed_source(self, work_id, chapter_id, revision_id):
        with self.db.connection() as conn:
            conn.execute('BEGIN')
            _, revision = self._confirmed_source(conn, work_id, chapter_id, revision_id)
            return {'content': revision['content'], 'title': revision['title'], 'revision_id': revision['id']}

    def _validated_source(self, conn, work_id, payload):
        chapter, revision = self._confirmed_source(conn, work_id, payload.chapter_id, payload.revision_id)
        end = payload.start + len(payload.quote)
        if not payload.quote.strip() or revision['content'][payload.start:end] != payload.quote:
            raise DomainError('INVALID_THREAD_EVIDENCE', '请选用确认稿里一段原样的正文，最多 600 字符。', 422)
        return chapter

    def _editable_thread(self, conn, work_id, thread_id, expected_version):
        thread = self._thread(conn, work_id, thread_id)
        self._check_version(thread, expected_version)
        if thread['archived']:
            raise DomainError('THREAD_ARCHIVED', '请先恢复这条线索，再更新进展。', 409)

    @staticmethod
    def _last_event(conn, thread_id):
        return conn.execute('''SELECT e.*,c.number FROM story_thread_events e JOIN chapters c ON c.id=e.chapter_id
                               WHERE e.thread_id=? ORDER BY e.sequence DESC LIMIT 1''', (thread_id,)).fetchone()

    def append(self, work_id, thread_id, payload):
        with self.db.connection(write=True) as conn:
            self._editable_thread(conn, work_id, thread_id, payload.expected_version)
            last = self._last_event(conn, thread_id)
            allowed = ('advanced', 'resolved') if last else ('planted',)
            if payload.kind not in allowed or (last and last['kind'] == 'resolved'):
                raise DomainError('INVALID_THREAD_TRANSITION', '请先记录埋设，再按顺序记录推进或回收。', 409)
            if conn.execute('''SELECT 1 FROM story_thread_events e JOIN chapters c ON c.id=e.chapter_id
                              WHERE e.thread_id=? AND (c.confirmed_revision_id IS NOT e.revision_id
                                  OR c.confirmed_draft_version IS NOT c.draft_version)''', (thread_id,)).fetchone():
                raise DomainError('THREAD_REVIEW_REQUIRED', '之前的进展依据已过期，请先复核后再记录新的进展。', 409)
            chapter = self._validated_source(conn, work_id, payload)
            if last and chapter['number'] < last['number']:
                raise DomainError('INVALID_THREAD_ORDER', '请选择和上次记录相同或更晚的章节。', 422)
            sequence = last['sequence'] + 1 if last else 1
            if sequence > 100:
                raise DomainError('THREAD_EVENT_LIMIT', '每条线索最多保存 100 条进展。', 422)
            conn.execute('INSERT INTO story_thread_events VALUES(?,?,?,?,?,?,?,?,?)', (
                uid(), thread_id, sequence, payload.kind, payload.chapter_id, payload.revision_id,
                payload.start, payload.quote, payload.note,
            ))
            conn.execute('UPDATE story_threads SET version=version+1 WHERE id=?', (thread_id,))
            return self._state(conn, work_id, thread_id)

    def _event(self, conn, thread_id, event_id):
        event = self.db.required(conn, 'story_thread_events', event_id)
        if event['thread_id'] != thread_id:
            raise DomainError('NOT_FOUND', '这项记录不属于当前线索。', 404)
        return event

    def revise(self, work_id, thread_id, event_id, payload):
        with self.db.connection(write=True) as conn:
            self._editable_thread(conn, work_id, thread_id, payload.expected_version)
            event = self._event(conn, thread_id, event_id)
            if event['chapter_id'] != payload.chapter_id:
                raise DomainError('INVALID_THREAD_SOURCE', '复核需要使用同一章的最新确认稿。', 422)
            self._validated_source(conn, work_id, payload)
            conn.execute('UPDATE story_thread_events SET revision_id=?,start=?,quote=?,note=? WHERE id=?',
                         (payload.revision_id, payload.start, payload.quote, payload.note, event_id))
            conn.execute('UPDATE story_threads SET version=version+1 WHERE id=?', (thread_id,))
            return self._state(conn, work_id, thread_id)

    def undo(self, work_id, thread_id, event_id, expected_version):
        with self.db.connection(write=True) as conn:
            self._editable_thread(conn, work_id, thread_id, expected_version)
            last = self._last_event(conn, thread_id)
            if not last or last['id'] != event_id:
                raise DomainError('INVALID_THREAD_ORDER', '只能撤销最近一条记录。', 409)
            conn.execute('DELETE FROM story_thread_events WHERE id=?', (event_id,))
            conn.execute('UPDATE story_threads SET version=version+1 WHERE id=?', (thread_id,))
            return self._state(conn, work_id, thread_id)

    def source(self, work_id, thread_id, event_id):
        with self.db.connection() as conn:
            conn.execute('BEGIN')
            self._thread(conn, work_id, thread_id)
            event = self._event(conn, thread_id, event_id)
            revision = self.db.required(conn, 'revisions', event['revision_id'])
            return {'revision_id': revision['id'], 'content': revision['content'], 'title': revision['title'],
                    'start': event['start'], 'end': event['start'] + len(event['quote']), 'quote': event['quote']}
