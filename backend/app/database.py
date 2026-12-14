"""SQLite 短事务、不可变修订与条件写入。外部模型调用不持有连接。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
from uuid import uuid4


class DomainError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        self.code, self.message, self.status = code, message, status
        super().__init__(message)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def uid() -> str:
    return uuid4().hex


def idea_hash(idea: str) -> str:
    return hashlib.sha256(idea.encode('utf-8')).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS works (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, idea TEXT NOT NULL, genre TEXT NOT NULL,
 target_words INTEGER NOT NULL, setup TEXT, source TEXT NOT NULL CHECK(source IN ('ai','demo')),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chapters (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), number INTEGER NOT NULL,
 title TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', draft_version INTEGER NOT NULL DEFAULT 1,
 confirmed_revision_id TEXT REFERENCES revisions(id), confirmed_draft_version INTEGER,
 updated_at TEXT NOT NULL, UNIQUE(work_id,number)
);
CREATE TABLE IF NOT EXISTS revisions (
 id TEXT PRIMARY KEY, chapter_id TEXT NOT NULL REFERENCES chapters(id), title TEXT NOT NULL,
 content TEXT NOT NULL, kind TEXT NOT NULL, draft_version INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS revisions_chapter ON revisions(chapter_id,created_at);
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), chapter_id TEXT NOT NULL REFERENCES chapters(id),
 status TEXT NOT NULL, stage TEXT NOT NULL, message TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
 candidate_id TEXT, applied INTEGER NOT NULL DEFAULT 0, error TEXT,
 input_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_job ON jobs(work_id) WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS candidates (
 id TEXT PRIMARY KEY, chapter_id TEXT NOT NULL REFERENCES chapters(id), job_id TEXT NOT NULL REFERENCES jobs(id),
 content TEXT NOT NULL, base_draft_version INTEGER NOT NULL, created_at TEXT NOT NULL
);
"""


class Database:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.path = self.directory / 'fiction.sqlite3'
        self.settings_path = self.directory / 'model-settings.json'
        self.settings_lock = threading.Lock()
        from .planning_storage import PlanningStorage
        from .memory_storage import MemoryStorage
        from .rewrite_storage import RewriteStorage
        from .cover_storage import CoverStorage
        from .constraints import ConstraintsStorage
        from .review_storage import ReviewStorage
        from .foreshadowing import ForeshadowingStorage
        self.plans = PlanningStorage(self)
        self.memories = MemoryStorage(self)
        self.rewrites = RewriteStorage(self)
        self.covers = CoverStorage(self)
        self.constraints = ConstraintsStorage(self)
        self.reviews = ReviewStorage(self)
        self.foreshadowing = ForeshadowingStorage(self)

    def initialize(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.executescript(SCHEMA)
            from .planning_storage import PLANNING_SCHEMA
            conn.executescript(PLANNING_SCHEMA)
            from .memory_storage import MEMORY_SCHEMA
            conn.executescript(MEMORY_SCHEMA)
            from .rewrite_storage import REWRITE_SCHEMA
            conn.executescript(REWRITE_SCHEMA)
            from .cover_storage import COVER_SCHEMA
            conn.executescript(COVER_SCHEMA)
            from .constraints import CONSTRAINTS_SCHEMA
            conn.executescript(CONSTRAINTS_SCHEMA)
            from .review_storage import REVIEW_SCHEMA
            conn.executescript(REVIEW_SCHEMA)
            from .foreshadowing import FORESHADOWING_SCHEMA
            conn.executescript(FORESHADOWING_SCHEMA)
            from .rhythm import RHYTHM_SCHEMA
            conn.executescript(RHYTHM_SCHEMA)
            conn.execute("UPDATE jobs SET status='interrupted',stage='interrupted',message=?,error=?,updated_at=? WHERE status IN ('queued','running')",
                         ('上次生成被中断，请手动重新生成；已收到的文本保留供查看。', '服务中断，未自动重试模型调用。', now()))
            conn.execute("UPDATE planning_jobs SET status='interrupted',stage='interrupted',message=?,error=?,updated_at=? WHERE status IN ('queued','running')",
                         ('上次规划任务被中断，请手动重新生成。', '服务中断，未自动重试模型调用。', now()))
            conn.execute("UPDATE memory_jobs SET status='interrupted',message=?,error=?,updated_at=? WHERE status IN ('queued','running')",
                         ('上次记忆整理被中断，已保存记忆保持不变。', '服务中断，未自动重试模型调用。', now()))
            conn.execute("UPDATE rewrite_jobs SET status='interrupted',message=?,error=?,updated_at=? WHERE status IN ('queued','running')",
                         ('上次局部改写被中断，原文保持不变；部分结果仅供查看。', '服务中断，未自动重试模型调用。', now()))
            conn.execute("UPDATE cover_jobs SET status='interrupted',message=?,error=?,updated_at=? WHERE status IN ('queued','running')",
                         ('上次封面生成被中断，当前封面保持不变。', '服务中断，未自动重试图片模型。', now()))
            conn.execute("UPDATE review_jobs SET status='interrupted',message=?,error=?,updated_at=? WHERE status IN ('queued','running')",
                         ('上次审稿被中断，请手动重新检查；正文保持不变。', '服务中断，未自动重试审稿。', now()))

    @contextmanager
    def connection(self, write=False):
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA busy_timeout=5000')
        try:
            if write:
                conn.execute('BEGIN IMMEDIATE')
            yield conn
            if write:
                conn.commit()
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def required(conn, table, identity):
        # table is selected only by backend code, never from an HTTP input.
        row = conn.execute(f'SELECT * FROM {table} WHERE id=?', (identity,)).fetchone()
        if row is None:
            raise DomainError('NOT_FOUND', '内容不存在，请刷新列表。', 404)
        return dict(row)

    def settings(self, public=True):
        value = {'base_url': '', 'model': '', 'api_key': ''}
        if self.settings_path.exists():
            try:
                stored = json.loads(self.settings_path.read_text(encoding='utf-8'))
                if not isinstance(stored, dict) or any(not isinstance(stored.get(key, ''), str) for key in value):
                    raise ValueError('invalid configuration')
                value.update({k: stored.get(k, '') for k in value})
            except (OSError, ValueError, TypeError):
                raise DomainError('SETTINGS_UNREADABLE', '模型配置无法读取，请检查本地数据目录。', 500)
        if public:
            return {'base_url': value['base_url'], 'model': value['model'], 'has_api_key': bool(value['api_key'])}
        return value

    def save_settings(self, fields):
        with self.settings_lock:
            value = self.settings(public=False)
            value.update(fields)
            temporary = None
            try:
                descriptor, temporary = tempfile.mkstemp(prefix='model-settings-', suffix='.tmp', dir=self.directory)
                with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
                    json.dump(value, handle, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.settings_path)
                temporary = None
            except OSError:
                raise DomainError('SETTINGS_SAVE_FAILED', '模型配置保存失败，请检查数据目录权限。', 500) from None
            finally:
                if temporary:
                    Path(temporary).unlink(missing_ok=True)
            return self.settings()

    @staticmethod
    def chapter_dict(conn, row):
        chapter = dict(row)
        revision_id = chapter['confirmed_revision_id']
        revision = conn.execute('SELECT content FROM revisions WHERE id=? AND chapter_id=?', (revision_id, chapter['id'])).fetchone() if revision_id else None
        return {k: chapter[k] for k in ('id', 'work_id', 'number', 'title', 'content', 'draft_version', 'confirmed_revision_id', 'updated_at')} | {
            'confirmed_content': revision['content'] if revision else None,
            'has_unconfirmed_changes': not revision or chapter['confirmed_draft_version'] != chapter['draft_version'],
        }

    def _work(self, conn, identity):
        work = self.required(conn, 'works', identity)
        work['setup'] = json.loads(work['setup']) if work['setup'] else None
        work['idea_hash'] = idea_hash(work['idea'])
        work['chapters'] = [self.chapter_dict(conn, row) for row in conn.execute('SELECT * FROM chapters WHERE work_id=? ORDER BY number', (identity,))]
        work.update(self.covers.describe(conn, identity))
        return work

    def get_work(self, identity):
        with self.connection() as conn:
            return self._work(conn, identity)

    def list_works(self):
        with self.connection() as conn:
            return [self._work(conn, row['id']) for row in conn.execute('SELECT id FROM works ORDER BY updated_at DESC')]

    @staticmethod
    def _revision(conn, chapter, kind):
        identity = uid()
        conn.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?,?)', (identity, chapter['id'], chapter['title'], chapter['content'], kind, chapter['draft_version'], now()))
        return identity

    def _new_chapter(self, conn, work_id, number, content=''):
        chapter = {'id': uid(), 'work_id': work_id, 'number': number, 'title': f'第{number}章', 'content': content, 'draft_version': 1, 'updated_at': now()}
        conn.execute('INSERT INTO chapters(id,work_id,number,title,content,draft_version,updated_at) VALUES(:id,:work_id,:number,:title,:content,:draft_version,:updated_at)', chapter)
        self._revision(conn, chapter, 'initial')
        return self.required(conn, 'chapters', chapter['id'])

    def create_work(self, idea, genre='通用', target_words=2000, title=None, source='ai', content='', setup=None):
        identity, stamp = uid(), now()
        title = title or (idea.strip()[:22] + ('…' if len(idea.strip()) > 22 else ''))
        with self.connection(write=True) as conn:
            conn.execute('INSERT INTO works VALUES(?,?,?,?,?,?,?,?,?)', (identity, title, idea, genre, target_words, json.dumps(setup, ensure_ascii=False) if setup else None, source, stamp, stamp))
            self._new_chapter(conn, identity, 1, content)
            return self._work(conn, identity)

    def get_chapter(self, identity, work_id=None):
        with self.connection() as conn:
            conn.execute('BEGIN')
            chapter = self.required(conn, 'chapters', identity)
            if work_id is not None and chapter['work_id'] != work_id:
                raise DomainError('NOT_FOUND', '此章节不在当前作品中。', 404)
            return self.chapter_dict(conn, chapter)

    def _save_chapter(self, conn, chapter, content, title, expected_version, kind, force=False):
        if chapter['draft_version'] != expected_version:
            raise DomainError('VERSION_CONFLICT', '正文已有更新，请保留当前输入并比较最新版本。', 409)
        if not force and chapter['content'] == content and chapter['title'] == title:
            return chapter
        stamp = now()
        result = conn.execute('UPDATE chapters SET content=?,title=?,draft_version=draft_version+1,updated_at=? WHERE id=? AND draft_version=?', (content, title, stamp, chapter['id'], expected_version))
        if result.rowcount != 1:
            raise DomainError('VERSION_CONFLICT', '正文已被其他页面修改，请刷新后比较。', 409)
        saved = self.required(conn, 'chapters', chapter['id'])
        self._revision(conn, saved, kind)
        conn.execute('UPDATE works SET updated_at=? WHERE id=?', (stamp, chapter['work_id']))
        return saved

    def save_chapter(self, identity, content, expected_version, title=None):
        with self.connection(write=True) as conn:
            chapter = self.required(conn, 'chapters', identity)
            saved = self._save_chapter(conn, chapter, content, chapter['title'] if title is None else title, expected_version, 'edit')
            return self.chapter_dict(conn, saved)

    def revisions(self, identity):
        with self.connection() as conn:
            self.required(conn, 'chapters', identity)
            return [dict(row) for row in conn.execute('SELECT id,chapter_id,title,content,kind,created_at FROM revisions WHERE chapter_id=? ORDER BY created_at DESC,rowid DESC', (identity,))]

    def restore(self, identity, revision_id, expected_version):
        with self.connection(write=True) as conn:
            chapter = self.required(conn, 'chapters', identity)
            revision = self.required(conn, 'revisions', revision_id)
            if revision['chapter_id'] != identity:
                raise DomainError('REVISION_MISMATCH', '该历史版本不属于当前章节。', 409)
            saved = self._save_chapter(conn, chapter, revision['content'], revision['title'], expected_version, 'restore', force=True)
            return self.chapter_dict(conn, saved)

    def confirm(self, identity, expected_version):
        with self.connection(write=True) as conn:
            chapter = self.required(conn, 'chapters', identity)
            if chapter['draft_version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '正文已变化，请保存最新稿后重新确认。', 409)
            if not chapter['content'].strip():
                raise DomainError('EMPTY_CHAPTER', '请先写入正文，再确认本章。')
            if chapter['confirmed_draft_version'] == expected_version:
                return self.chapter_dict(conn, chapter)
            revision_id = self._revision(conn, chapter, 'confirmed')
            stamp = now()
            changed = conn.execute('UPDATE chapters SET confirmed_revision_id=?,confirmed_draft_version=?,updated_at=? WHERE id=? AND draft_version=?', (revision_id, expected_version, stamp, identity, expected_version))
            if changed.rowcount != 1:
                raise DomainError('VERSION_CONFLICT', '确认时正文已变化，请重试。', 409)
            conn.execute('UPDATE works SET updated_at=? WHERE id=?', (stamp, chapter['work_id']))
            return self.chapter_dict(conn, self.required(conn, 'chapters', identity))

    @staticmethod
    def public_job(row):
        return {key: bool(row[key]) if key == 'applied' else row[key] for key in ('id', 'work_id', 'chapter_id', 'status', 'stage', 'message', 'text', 'candidate_id', 'applied', 'error')}

    def job(self, identity, public=True):
        with self.connection() as conn:
            value = self.required(conn, 'jobs', identity)
            return self.public_job(value) if public else value

    def _prepare_generation(self, conn, work_id, operation, chapter_id, instruction, pack_manifest):
        """One read-only preparation path shared by preview and paid generation."""
        if operation not in ('first', 'regenerate', 'next'):
            raise DomainError('INVALID_OPERATION', '请选择首章、重新生成或下一章。', 422)
        work = self.required(conn, 'works', work_id)
        plan_basis = self.plans.prose_basis(conn, work)
        chapters = [dict(row) for row in conn.execute('SELECT * FROM chapters WHERE work_id=? ORDER BY number', (work_id,))]
        if operation == 'first':
            chapter = chapters[0]
            if chapter_id and chapter_id != chapter['id']:
                raise DomainError('CHAPTER_MISMATCH', '首章任务只能写第一章。', 409)
            if chapter['content'].strip():
                raise DomainError('CHAPTER_NOT_EMPTY', '首章已有正文，请使用重新生成并比较候选。', 409)
        elif operation == 'regenerate':
            if not chapter_id:
                raise DomainError('CHAPTER_REQUIRED', '请指定要重新生成的章节。', 422)
            chapter = self.required(conn, 'chapters', chapter_id)
            if chapter['work_id'] != work_id:
                raise DomainError('CHAPTER_MISMATCH', '章节不属于当前作品。', 409)
        else:
            previous = self.required(conn, 'chapters', chapter_id) if chapter_id else next((row for row in reversed(chapters) if row['content'].strip()), chapters[-1])
            if previous['work_id'] != work_id:
                raise DomainError('CHAPTER_MISMATCH', '章节不属于当前作品。', 409)
            if not previous['confirmed_revision_id'] or previous['confirmed_draft_version'] != previous['draft_version']:
                raise DomainError('CHAPTER_NOT_CONFIRMED', '请先保存并确认上一章的最新正文，再生成下一章。', 409)
            next_number = previous['number'] + 1
            existing = next((row for row in chapters if row['number'] == next_number), None)
            if existing and existing['content'].strip():
                raise DomainError('NEXT_CHAPTER_EXISTS', '下一章已有正文，请打开该章审改或重新生成。', 409)
            # A preview must not create an empty chapter or revision.
            chapter = existing or {'id': None, 'work_id': work_id, 'number': next_number,
                                   'title': f'第{next_number}章', 'content': '', 'draft_version': 1}
        if plan_basis['plan_document'] and not any(volume['start_chapter'] <= chapter['number'] <= volume['end_chapter'] for volume in plan_basis['plan_document']['volumes']):
            raise DomainError('PLAN_RANGE_EXCEEDED', '当前章超出已确认规划范围，请扩展并重新确认分卷规划。', 409)
        # Only immutable confirmed revisions become history. Drafts/candidates never enter it.
        history = []
        for row in chapters:
            if row['number'] >= chapter['number']:
                break
            if not row['confirmed_revision_id']:
                raise DomainError('CHAPTER_NOT_CONFIRMED', '前面的章节尚未确认，请按顺序确认后继续。', 409)
            revision = self.required(conn, 'revisions', row['confirmed_revision_id'])
            history.append({'chapter_id': row['id'], 'number': row['number'], 'revision_id': revision['id'], 'draft_version': row['draft_version'], 'confirmed_draft_version': row['confirmed_draft_version'], 'title': revision['title'], 'content': revision['content']})
        from .memory_storage import memory_context
        query = instruction or ''
        if plan_basis['plan_document']:
            from .planning import chapter_plan_context
            planned = chapter_plan_context(plan_basis['plan_document'], chapter['number'])
            query += '\n' + json.dumps(planned['当前章路线'] or planned['当前卷路线'], ensure_ascii=False)
        query += '\n' + '\n'.join(row['content'][-1200:] for row in history[-2:])
        memories = memory_context(conn, work_id, chapter['number'], query)
        inputs = {'operation': operation, 'base_draft_version': chapter['draft_version'], 'instruction': instruction or '', 'history': history,
                  'memory_context': memories, 'constraints': self.constraints.snapshot(conn, work_id),
                  'work_id': work_id, 'source_idea_hash': idea_hash(work['idea']), **plan_basis,
                  'title': work['title'], 'idea': work['idea'], 'genre': work['genre'], 'target_words': work['target_words'],
                  'number': chapter['number'], 'setup': json.loads(work['setup']) if work['setup'] else None,
                  'pack': pack_manifest, 'original_draft': chapter['content']}
        return chapter, inputs

    @staticmethod
    def _generation_token(chapter, inputs, requested_chapter_id):
        # Bind the requested operation and every source, not only visible excerpts.
        value = {'target_id': chapter['id'], 'target_title': chapter['title'],
                 'requested_chapter_id': requested_chapter_id, 'inputs': inputs}
        return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()

    def generation_preview(self, work_id, operation, chapter_id, instruction, pack_manifest):
        from .generation import preview_sections
        with self.connection() as conn:
            # Keep all preview reads on one SQLite snapshot without a write lock.
            conn.execute('BEGIN')
            chapter, inputs = self._prepare_generation(conn, work_id, operation, chapter_id, instruction, pack_manifest)
            token = self._generation_token(chapter, inputs, chapter_id)
            sections, warnings = preview_sections(inputs)
            return {'work_id': work_id, 'operation': operation, 'chapter_number': chapter['number'],
                    'context_token': token, 'sections': sections, 'warnings': warnings}

    def begin_job(self, work_id, operation, chapter_id, instruction, pack_manifest, context_token=None):
        with self.connection(write=True) as conn:
            self.required(conn, 'works', work_id)
            self.ensure_no_active_job(conn, work_id)
            try:
                chapter, inputs = self._prepare_generation(conn, work_id, operation, chapter_id, instruction, pack_manifest)
            except DomainError as exc:
                if context_token is not None and exc.status == 409:
                    raise DomainError('PREVIEW_STALE', '生成依据已变化，请重新预览参考资料后再生成；本次未调用模型。', 409) from None
                raise
            if context_token is not None and context_token != self._generation_token(chapter, inputs, chapter_id):
                raise DomainError('PREVIEW_STALE', '生成依据已变化，请重新预览参考资料后再生成；本次未调用模型。', 409)
            if chapter['id'] is None:
                chapter = self._new_chapter(conn, work_id, chapter['number'])
            identity, stamp = uid(), now()
            conn.execute('INSERT INTO jobs(id,work_id,chapter_id,status,stage,message,input_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                         (identity, work_id, chapter['id'], 'queued', 'queued', '任务已排队。', json.dumps(inputs, ensure_ascii=False), stamp, stamp))
            # Once real generation is requested this work must no longer claim no AI calls.
            conn.execute("UPDATE works SET source='ai',updated_at=? WHERE id=?", (stamp, work_id))
            return self.public_job(self.required(conn, 'jobs', identity))

    @staticmethod
    def ensure_no_active_job(conn, work_id):
        # Both callers hold BEGIN IMMEDIATE, making this cross-table check atomic.
        for table in ('jobs', 'planning_jobs', 'memory_jobs', 'rewrite_jobs', 'review_jobs'):
            if conn.execute(f"SELECT 1 FROM {table} WHERE work_id=? AND status IN ('queued','running')", (work_id,)).fetchone():
                raise DomainError('GENERATION_RUNNING', '这部作品已有正文、局部改写、规划、记忆整理或审稿任务，请等待完成或取消。', 409)

    def progress(self, identity, stage, message, text=None):
        with self.connection(write=True) as conn:
            if text is None:
                result = conn.execute("UPDATE jobs SET status='running',stage=?,message=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (stage, message, now(), identity))
            else:
                result = conn.execute("UPDATE jobs SET status='running',stage=?,message=?,text=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (stage, message, text, now(), identity))
            return result.rowcount == 1

    def save_setup(self, job_id, setup):
        with self.connection(write=True) as conn:
            job = self.required(conn, 'jobs', job_id)
            if job['status'] not in ('queued', 'running'):
                return False
            if not self._sources_current(conn, json.loads(job['input_json']), job['work_id']):
                raise DomainError('CONTEXT_CHANGED', '总纲、规划、关键设定或参考资料在准备期间已变化，请重新生成。', 409)
            conn.execute('UPDATE works SET setup=?,updated_at=? WHERE id=? AND setup IS NULL', (json.dumps(setup, ensure_ascii=False), now(), job['work_id']))
            return True

    def terminate_job(self, identity, status, message):
        with self.connection(write=True) as conn:
            conn.execute("UPDATE jobs SET status=?,stage=?,message=?,error=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (status, status, message, message if status in ('failed', 'interrupted') else None, now(), identity))
            return self.public_job(self.required(conn, 'jobs', identity))

    def _sources_current(self, conn, inputs, work_id):
        work = conn.execute('SELECT idea FROM works WHERE id=?', (work_id,)).fetchone()
        # Legacy job snapshots already carry the idea, so old candidates are protected too.
        expected_idea = inputs.get('source_idea_hash', idea_hash(inputs.get('idea', '')))
        if not work or idea_hash(work['idea']) != expected_idea:
            return False
        if not self.constraints.current(conn, work_id, inputs):
            return False
        plan = conn.execute('SELECT version,confirmed_version FROM work_plans WHERE work_id=?', (work_id,)).fetchone()
        if (plan['version'] if plan else 0) != inputs.get('plan_version', 0) or (plan['confirmed_version'] if plan else None) != inputs.get('confirmed_plan_version'):
            return False
        from .memory_storage import context_signature, memory_context
        memory_snapshot = inputs.get('memory_context')
        if memory_snapshot is not None:
            if memory_snapshot['signature'] != context_signature(conn, work_id, inputs['number']):
                return False
        elif memory_context(conn, work_id, inputs['number'], '')['available_chapters']:
            # Legacy candidates did not know these reviewed facts.
            return False
        for source in inputs['history']:
            chapter = conn.execute('SELECT confirmed_revision_id,draft_version,confirmed_draft_version FROM chapters WHERE id=?', (source['chapter_id'],)).fetchone()
            if not chapter or chapter['confirmed_revision_id'] != source['revision_id'] or chapter['draft_version'] != source['draft_version']:
                return False
        return True

    def finish_job(self, identity, content):
        if not isinstance(content, str) or not content.strip() or len(content) > 100000:
            raise DomainError('INVALID_GENERATION', '模型正文为空或超过本地限制，不能保存为完整候选。')
        with self.connection(write=True) as conn:
            job = self.required(conn, 'jobs', identity)
            if job['status'] not in ('queued', 'running'):
                return False
            inputs = json.loads(job['input_json'])
            candidate_id = uid()
            conn.execute('INSERT INTO candidates VALUES(?,?,?,?,?,?)', (candidate_id, job['chapter_id'], identity, content, inputs['base_draft_version'], now()))
            chapter = self.required(conn, 'chapters', job['chapter_id'])
            applied = False
            sources_current = self._sources_current(conn, inputs, job['work_id'])
            if inputs['operation'] != 'regenerate' and not chapter['content'].strip() and chapter['draft_version'] == inputs['base_draft_version'] and sources_current:
                self._save_chapter(conn, chapter, content, chapter['title'], chapter['draft_version'], 'ai_draft')
                applied = True
            message = '正文已生成并保存为待审稿，请审改后确认。' if applied else '候选已生成，当前正文未覆盖；请比较后采用。'
            if not sources_current:
                message = '候选已生成，但总纲、规划、关键设定、作品记忆或前文已变化；可查看或复制，请基于最新确认资料重新生成。'
            conn.execute("UPDATE jobs SET status='completed',stage='completed',message=?,text=?,candidate_id=?,applied=?,updated_at=? WHERE id=?", (message, content, candidate_id, int(applied), now(), identity))
            return True

    def candidate(self, identity):
        with self.connection() as conn:
            value = self.required(conn, 'candidates', identity)
            return {key: value[key] for key in ('id', 'chapter_id', 'content', 'base_draft_version', 'created_at')}

    def apply_candidate(self, identity, expected_version):
        with self.connection(write=True) as conn:
            candidate = self.required(conn, 'candidates', identity)
            chapter = self.required(conn, 'chapters', candidate['chapter_id'])
            job = self.required(conn, 'jobs', candidate['job_id'])
            if job['status'] != 'completed':
                raise DomainError('CANDIDATE_UNAVAILABLE', '任务未完整完成，不能采用为正文。', 409)
            if chapter['draft_version'] != expected_version or expected_version != candidate['base_draft_version']:
                raise DomainError('VERSION_CONFLICT', '候选所依据的正文已变化；请比较或复制内容，不能覆盖新稿。', 409)
            if not self._sources_current(conn, json.loads(job['input_json']), job['work_id']):
                raise DomainError('CONTEXT_CHANGED', '候选所依据的总纲、规划、关键设定、作品记忆或前文已变化，请重新生成。', 409)
            saved = self._save_chapter(conn, chapter, candidate['content'], chapter['title'], expected_version, 'candidate')
            conn.execute('UPDATE jobs SET applied=1,updated_at=? WHERE id=?', (now(), job['id']))
            return self.chapter_dict(conn, saved)
