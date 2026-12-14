"""Versioned partial rewrites: a completed candidate replaces one exact codepoint range."""
from __future__ import annotations

import json

from .database import DomainError, idea_hash, now, uid
from .memory_storage import memory_context
from .writing_packs import writing_pack


REWRITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS rewrite_jobs (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), chapter_id TEXT NOT NULL REFERENCES chapters(id),
 status TEXT NOT NULL, message TEXT NOT NULL, error TEXT, text TEXT NOT NULL DEFAULT '',
 base_draft_version INTEGER NOT NULL, "start" INTEGER NOT NULL, "end" INTEGER NOT NULL,
 selected_text TEXT NOT NULL, instruction TEXT NOT NULL, applied INTEGER NOT NULL DEFAULT 0,
 input_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_rewrite_job ON rewrite_jobs(work_id) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS rewrite_jobs_chapter ON rewrite_jobs(chapter_id,created_at);
"""


def _replacement(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 12000:
        raise DomainError('INVALID_REWRITE', '替换片段须包含实际文字，且不超过 12000 字符；空白和换行会原样保留。', 422)
    return value


class RewriteStorage:
    def __init__(self, db):
        self.db = db

    def _sources_current(self, conn, job):
        chapter = conn.execute('SELECT * FROM chapters WHERE id=? AND work_id=?', (job['chapter_id'], job['work_id'])).fetchone()
        inputs = json.loads(job['input_json'])
        return bool(chapter and chapter['draft_version'] == job['base_draft_version']
                    and chapter['content'] == inputs['original_draft']
                    and chapter['content'][job['start']:job['end']] == job['selected_text']
                    and self.db._sources_current(conn, inputs, job['work_id']))

    def _public(self, conn, row):
        row = dict(row)
        result = {key: row[key] for key in ('id', 'work_id', 'chapter_id', 'status', 'message', 'error', 'text',
                                           'base_draft_version', 'start', 'end', 'selected_text', 'instruction')}
        return result | {'applied': bool(row['applied']),
                         'can_apply': bool(row['status'] == 'completed' and not row['applied'] and self._sources_current(conn, row))}

    def begin(self, chapter_id, expected_version, start, end, selected_text, instruction):
        if type(expected_version) is not int or expected_version < 1:
            raise DomainError('INVALID_INPUT', '请提供有效的正文版本号。', 422)
        if type(start) is not int or type(end) is not int or start < 0 or end <= start:
            raise DomainError('INVALID_SELECTION', '选区范围须为从 0 开始的整数索引，结束位置必须大于开始位置。', 422)
        if not isinstance(selected_text, str) or not selected_text.strip() or len(selected_text) > 6000:
            raise DomainError('INVALID_SELECTION', '请选择包含实际文字且不超过 6000 字符的正文片段。', 422)
        if not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 3000:
            raise DomainError('INVALID_INSTRUCTION', '请填写 1–3000 字符的局部改写要求。', 422)
        with self.db.connection(write=True) as conn:
            chapter = self.db.required(conn, 'chapters', chapter_id)
            self.db.ensure_no_active_job(conn, chapter['work_id'])
            work = self.db.required(conn, 'works', chapter['work_id'])
            if chapter['draft_version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '正文已有更新，请保存最新稿并重新选择改写片段。', 409)
            original = chapter['content']
            if len(original) > 200000:
                raise DomainError('REWRITE_SOURCE_TOO_LONG', '本章超过 200000 字符，暂不能进行局部改写；原文未被截断。', 422)
            if end > len(original) or original[start:end] != selected_text:
                raise DomainError('SELECTION_CHANGED', '选区与当前已保存正文不一致，请重新选择片段；中文和表情按完整 Unicode 字符计数。', 409)
            current_hash = idea_hash(work['idea'])
            plan = conn.execute('SELECT version,confirmed_version,source_idea_hash FROM work_plans WHERE work_id=?', (work['id'],)).fetchone()
            plan_context = None
            if plan and plan['confirmed_version'] == plan['version'] and plan['source_idea_hash'] == current_hash:
                revision = conn.execute('SELECT document FROM plan_revisions WHERE work_id=? AND version=?', (work['id'], plan['version'])).fetchone()
                if revision:
                    from .planning import chapter_plan_context
                    plan_context = chapter_plan_context(json.loads(revision['document']), chapter['number'])
                    # Local phrasing must not reveal later-volume directions.
                    plan_context.pop('全书分卷方向', None)
            memories = memory_context(conn, work['id'], chapter['number'], selected_text + '\n' + instruction)
            inputs = {'work_id': work['id'], 'chapter_id': chapter_id, 'number': chapter['number'], 'title': chapter['title'],
                      'constraints': self.db.constraints.snapshot(conn, work['id']),
                      'idea': work['idea'], 'source_idea_hash': current_hash, 'genre': work['genre'],
                      'plan_version': plan['version'] if plan else 0, 'confirmed_plan_version': plan['confirmed_version'] if plan else None,
                      'plan_context': plan_context, 'memory_context': memories, 'history': [], 'pack': writing_pack(work['genre']),
                      'base_draft_version': expected_version, 'original_draft': original, 'start': start, 'end': end,
                      'selected_text': selected_text, 'before_text': original[max(0, start - 1500):start],
                      'after_text': original[end:end + 1500], 'instruction': instruction}
            identity, stamp = uid(), now()
            conn.execute('''INSERT INTO rewrite_jobs(id,work_id,chapter_id,status,message,base_draft_version,"start","end",selected_text,instruction,input_json,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                         (identity, work['id'], chapter_id, 'queued', '局部改写任务已排队。', expected_version, start, end, selected_text, instruction,
                          json.dumps(inputs, ensure_ascii=False), stamp, stamp))
            conn.execute("UPDATE works SET source='ai',updated_at=? WHERE id=?", (stamp, work['id']))
            return self._public(conn, self.db.required(conn, 'rewrite_jobs', identity))

    def job(self, identity, public=True):
        with self.db.connection() as conn:
            row = self.db.required(conn, 'rewrite_jobs', identity)
            return self._public(conn, row) if public else row

    def latest(self, chapter_id):
        with self.db.connection() as conn:
            self.db.required(conn, 'chapters', chapter_id)
            row = conn.execute('SELECT * FROM rewrite_jobs WHERE chapter_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1', (chapter_id,)).fetchone()
            return {'job': self._public(conn, row) if row else None}

    def progress(self, identity, message, text=None):
        if text is not None and (not isinstance(text, str) or len(text) > 100000):
            raise DomainError('INVALID_REWRITE', '模型返回片段超过本地预览限制，部分内容只能查看，不能采用。', 422)
        with self.db.connection(write=True) as conn:
            if text is None:
                changed = conn.execute("UPDATE rewrite_jobs SET status='running',message=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (message, now(), identity))
            else:
                changed = conn.execute("UPDATE rewrite_jobs SET status='running',message=?,text=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (message, text, now(), identity))
            return changed.rowcount == 1

    def terminate(self, identity, status, msg):
        if status not in ('cancelled', 'failed', 'interrupted'):
            raise ValueError('Unsupported rewrite task terminal state')
        with self.db.connection(write=True) as conn:
            conn.execute("UPDATE rewrite_jobs SET status=?,message=?,error=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (status, msg, msg if status != 'cancelled' else None, now(), identity))
            return self._public(conn, self.db.required(conn, 'rewrite_jobs', identity))

    def finish(self, identity, text):
        with self.db.connection(write=True) as conn:
            job = self.db.required(conn, 'rewrite_jobs', identity)
            if job['status'] not in ('queued', 'running'):
                return False
            text = _replacement(text)
            current = self._sources_current(conn, job)
            message = '替换片段已生成，请比较并按需修改；采用前原文保持不变。' if current else '替换片段已生成，但关键设定、原文、总纲、规划或记忆依据已变化；仅供查看或复制，请重新选择片段生成。'
            changed = conn.execute("UPDATE rewrite_jobs SET status='completed',message=?,text=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (message, text, now(), identity))
            return changed.rowcount == 1

    def apply(self, identity, expected_version, replacement=None):
        if type(expected_version) is not int or expected_version < 1:
            raise DomainError('INVALID_INPUT', '请提供有效的正文版本号。', 422)
        with self.db.connection(write=True) as conn:
            job = self.db.required(conn, 'rewrite_jobs', identity)
            if job['status'] != 'completed':
                raise DomainError('CANDIDATE_UNAVAILABLE', '局部改写未完整完成，部分文本不能采用。', 409)
            if job['applied']:
                raise DomainError('REWRITE_ALREADY_APPLIED', '这份替换片段已经采用，不能重复应用。', 409)
            chapter = self.db.required(conn, 'chapters', job['chapter_id'])
            if expected_version != job['base_draft_version'] or chapter['draft_version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '本章正文已有更新，请保留当前内容；旧片段不能覆盖新稿。', 409)
            if not self._sources_current(conn, job):
                raise DomainError('CONTEXT_CHANGED', '关键设定、原文、总纲、规划或作品记忆已变化，不能采用此片段；请重新选择并生成。', 409)
            text = _replacement(job['text'] if replacement is None else replacement)
            original = json.loads(job['input_json'])['original_draft']
            content = original[:job['start']] + text + original[job['end']:]
            if len(content) > 200000:
                raise DomainError('REWRITE_RESULT_TOO_LONG', '替换后正文将超过 200000 字符，请缩短替换片段；原文未改动。', 422)
            saved = self.db._save_chapter(conn, chapter, content, chapter['title'], expected_version, 'partial_rewrite', force=True)
            conn.execute('UPDATE rewrite_jobs SET applied=1,updated_at=? WHERE id=?', (now(), identity))
            return self.db.chapter_dict(conn, saved)
