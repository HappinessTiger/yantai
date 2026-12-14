"""Immutable review sources and separately versioned author decisions."""
from __future__ import annotations

import hashlib
import json

from .database import DomainError, idea_hash, now, uid
from .generation import confirmed_context
from .memory_storage import memory_context
from .review_schema import parse_report
from .writing_packs import writing_pack


REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_jobs (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), chapter_id TEXT NOT NULL REFERENCES chapters(id),
 status TEXT NOT NULL, message TEXT NOT NULL, error TEXT, base_draft_version INTEGER NOT NULL,
 instruction TEXT NOT NULL, input_json TEXT NOT NULL, report_json TEXT,
 decisions_json TEXT NOT NULL DEFAULT '{}', decision_version INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_review_job ON review_jobs(work_id) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS review_jobs_chapter ON review_jobs(chapter_id,created_at);
"""


def _previous_basis(conn, work_id, number):
    rows = [dict(row) for row in conn.execute(
        'SELECT id,number,draft_version,confirmed_revision_id,confirmed_draft_version FROM chapters WHERE work_id=? AND number<? ORDER BY number,id',
        (work_id, number))]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _source_text(value):
    """Keep string values intact, so quoted newlines remain locatable."""
    if isinstance(value, dict):
        return '\n'.join(f'{key}：\n{_source_text(item)}' for key, item in value.items())
    if isinstance(value, list):
        return '\n'.join(f'第 {index + 1} 项：\n{_source_text(item)}' for index, item in enumerate(value))
    if value is None:
        return '（无）'
    if isinstance(value, bool):
        return '是' if value else '否'
    return str(value)


class ReviewStorage:
    def __init__(self, db):
        self.db = db

    def _current(self, conn, job, inputs=None):
        inputs = inputs or json.loads(job['input_json'])
        chapter = conn.execute('SELECT * FROM chapters WHERE id=? AND work_id=?', (job['chapter_id'], job['work_id'])).fetchone()
        return bool(chapter and chapter['draft_version'] == job['base_draft_version']
                    and chapter['content'] == inputs['original_draft']
                    and _previous_basis(conn, job['work_id'], inputs['number']) == inputs['previous_basis']
                    and self.db._sources_current(conn, inputs, job['work_id']))

    def _public(self, conn, row):
        row = dict(row)
        inputs = json.loads(row['input_json'])
        report = json.loads(row['report_json']) if row['report_json'] else None
        decisions = json.loads(row['decisions_json'])
        if report:
            for issue in report['issues']:
                issue.update(decisions.get(issue['id'], {'status': 'open', 'note': ''}))
        return {key: row[key] for key in ('id', 'work_id', 'chapter_id', 'status', 'message', 'error', 'base_draft_version', 'instruction', 'decision_version')} | {
            'current': self._current(conn, row, inputs), 'scope': inputs['scope'], 'sources': inputs['source_catalog'], 'report': report,
        }

    def begin(self, chapter_id, expected_version, instruction=''):
        if type(expected_version) is not int or expected_version < 1:
            raise DomainError('INVALID_INPUT', '请提供有效的正文版本号。', 422)
        if not isinstance(instruction, str) or len(instruction) > 2000:
            raise DomainError('INVALID_INPUT', '审稿要求最多 2000 字符。', 422)
        with self.db.connection(write=True) as conn:
            chapter = self.db.required(conn, 'chapters', chapter_id)
            self.db.ensure_no_active_job(conn, chapter['work_id'])
            if chapter['draft_version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '正文已有更新，请保存最新稿后重新开始审稿。', 409)
            original = chapter['content']
            if not original.strip() or len(original) > 30000:
                raise DomainError('REVIEW_SOURCE_LENGTH', '审稿需要非空的本章保存稿，且最多 30000 字符；不会截断正文后声称已检查全章。', 422)
            work = self.db.required(conn, 'works', chapter['work_id'])
            work_id, number = work['id'], chapter['number']
            current_hash = idea_hash(work['idea'])
            plan = conn.execute('SELECT version,confirmed_version,source_idea_hash FROM work_plans WHERE work_id=?', (work_id,)).fetchone()
            plan_context = None
            warnings = ['仅检查本章保存稿与本次提供的资料，不代表已阅读全书。引用可定位只证明文字存在，AI 的判断仍需作者核对。']
            if plan and plan['confirmed_version'] == plan['version'] and plan['source_idea_hash'] == current_hash:
                revision = conn.execute('SELECT document FROM plan_revisions WHERE work_id=? AND version=?', (work_id, plan['version'])).fetchone()
                if revision:
                    from .planning import chapter_plan_context
                    plan_context = chapter_plan_context(json.loads(revision['document']), number)
                    plan_context.pop('全书分卷方向', None)
                    if plan_context['当前章路线'] is None:
                        warnings.append('本章没有已确认的逐章路线，本次仅参考有效规划中的设定和相关卷方向。')
            if plan_context is None:
                warnings.append('当前没有可用的已确认规划，本次参考作者总纲；总纲是创作意图，不是已发生的事实。')
            previous_rows = [dict(row) for row in conn.execute(
                '''SELECT c.id,c.number,c.draft_version,c.confirmed_revision_id,c.confirmed_draft_version,r.draft_version AS revision_draft_version
                   FROM chapters c LEFT JOIN revisions r ON r.id=c.confirmed_revision_id AND r.chapter_id=c.id AND r.kind='confirmed'
                   WHERE c.work_id=? AND c.number<? ORDER BY c.number''', (work_id, number))]
            history, missing = [], 0
            for row in previous_rows:
                if not row['confirmed_revision_id'] or row['draft_version'] != row['confirmed_draft_version'] or row['revision_draft_version'] != row['draft_version']:
                    missing += 1
                    continue
                history.append({'chapter_id': row['id'], 'number': row['number'], 'revision_id': row['confirmed_revision_id'],
                                'draft_version': row['draft_version'], 'confirmed_draft_version': row['confirmed_draft_version']})
            if missing:
                warnings.append(f'有 {missing} 章前文尚未确认最新稿，未将这些章节的旧确认稿或新草稿用作本次事实依据。')
            recent_input = []
            for source in history[-3:]:
                revision = self.db.required(conn, 'revisions', source['revision_id'])
                recent_input.append(source | {'content': revision['content'], 'title': revision['title']})
            recent = confirmed_context(recent_input)
            if any(source['excerpt_only'] for source in recent):
                warnings.append('最近确认原文达到 18000 字符预算，部分较早章节只提供尾部片段；未提供的段落未被核对。')
            if len(history) > len(recent):
                warnings.append('原文仅提供最近最多三章；更早情节仅在选中的有效已审核记忆中提供。')
            memories = memory_context(conn, work_id, number, instruction + '\n' + original)
            if memories['stale_chapters']:
                warnings.append(f"有 {memories['stale_chapters']} 章记忆待复核，本次未作为依据。")
            if memories['omitted_entries']:
                warnings.append(f"受检索预算限制，{memories['omitted_entries']} 条有效记忆未选入本次审稿。")
            constraints = self.db.constraints.snapshot(conn, work_id)
            sources = [{'id': 'draft', 'kind': 'draft', 'label': f'第 {number} 章保存稿 · v{expected_version}',
                        'text': original, 'chapter_number': number}]
            for source in recent:
                sources.append({'id': f"confirmed_{source['chapter_number']}", 'kind': 'confirmed',
                                'label': f"第 {source['chapter_number']} 章确认原文" + ('（仅尾部片段）' if source['excerpt_only'] else ''),
                                'text': source['text'], 'chapter_number': source['chapter_number'], 'revision_id': source['revision_id']})
            for index, entry in enumerate(constraints['entries']):
                sources.append({'id': f'constraint_{index + 1}', 'kind': 'constraint', 'label': f"关键设定：{entry['title']}",
                                'text': entry['title'] + '\n' + entry['content']})
            if plan_context is not None:
                sources.append({'id': 'plan', 'kind': 'plan', 'label': f"已确认规划 · v{plan['confirmed_version']}", 'text': _source_text(plan_context)})
            else:
                sources.append({'id': 'outline', 'kind': 'outline', 'label': '作者总纲（创作意图）', 'text': work['idea']})
            for memory in memories['items']:
                sources.append({'id': f"memory_{memory['chapter_number']}", 'kind': 'memory',
                                'label': f"第 {memory['chapter_number']} 章已审核记忆", 'text': _source_text({'摘要': memory['summary'], '条目': memory['entries']}),
                                'chapter_number': memory['chapter_number'], 'revision_id': memory['revision_id']})
            if sum(len(source['text']) for source in sources) > 120000:
                raise DomainError('REVIEW_CONTEXT_TOO_LONG', '本次审稿资料合计超过 120000 字符，请精简规划或设定后重试；未截断资料，也未调用模型。', 422)
            scope = {'target_chars': len(original), 'previous_chapters': [source['chapter_number'] for source in recent],
                     'memory_chapters': memories['selected_chapters'], 'omitted_entries': memories['omitted_entries'],
                     'stale_chapters': memories['stale_chapters'], 'plan_included': plan_context is not None,
                     'constraints_count': len(constraints['entries']), 'warnings': warnings}
            inputs = {'work_id': work_id, 'chapter_id': chapter_id, 'number': number, 'title': chapter['title'], 'genre': work['genre'],
                      'base_draft_version': expected_version, 'original_draft': original, 'idea': work['idea'], 'source_idea_hash': current_hash,
                      'plan_version': plan['version'] if plan else 0, 'confirmed_plan_version': plan['confirmed_version'] if plan else None,
                      'history': history, 'previous_basis': _previous_basis(conn, work_id, number), 'memory_context': memories,
                      'constraints': constraints, 'instruction': instruction, 'pack': writing_pack(work['genre']),
                      'source_catalog': sources, 'scope': scope}
            identity, stamp = uid(), now()
            conn.execute('''INSERT INTO review_jobs(id,work_id,chapter_id,status,message,base_draft_version,instruction,input_json,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?,?,?)''',
                         (identity, work_id, chapter_id, 'queued', '审稿任务已排队，正文保持不变。', expected_version, instruction, json.dumps(inputs, ensure_ascii=False), stamp, stamp))
            conn.execute("UPDATE works SET source='ai',updated_at=? WHERE id=?", (stamp, work_id))
            return self._public(conn, self.db.required(conn, 'review_jobs', identity))

    def job(self, identity, public=True):
        with self.db.connection() as conn:
            row = self.db.required(conn, 'review_jobs', identity)
            return self._public(conn, row) if public else row

    def latest(self, chapter_id):
        with self.db.connection() as conn:
            self.db.required(conn, 'chapters', chapter_id)
            row = conn.execute('SELECT * FROM review_jobs WHERE chapter_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1', (chapter_id,)).fetchone()
            return {'job': self._public(conn, row) if row else None}

    def progress(self, identity, message):
        with self.db.connection(write=True) as conn:
            result = conn.execute("UPDATE review_jobs SET status='running',message=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (message, now(), identity))
            return result.rowcount == 1

    def finish(self, identity, value):
        with self.db.connection(write=True) as conn:
            row = self.db.required(conn, 'review_jobs', identity)
            if row['status'] not in ('queued', 'running'):
                return False
            inputs = json.loads(row['input_json'])
            report = parse_report(value, inputs['source_catalog'])
            current = self._current(conn, row, inputs)
            message = '审稿报告已生成，请核对问题与出处；正文未修改。' if report['issues'] else '本次提供的资料范围内未返回问题；这不代表全书无矛盾，正文未修改。'
            if not current:
                message = '审稿已完成，但正文或参考资料已经变化；旧报告仅供查看，请基于最新稿重新审查。'
            result = conn.execute("UPDATE review_jobs SET status='completed',message=?,report_json=?,updated_at=? WHERE id=? AND status IN ('queued','running')",
                                  (message, json.dumps(report, ensure_ascii=False), now(), identity))
            return result.rowcount == 1

    def terminate(self, identity, status, message):
        if status not in ('cancelled', 'interrupted', 'failed'):
            raise ValueError('Unsupported review terminal state')
        with self.db.connection(write=True) as conn:
            conn.execute("UPDATE review_jobs SET status=?,message=?,error=?,updated_at=? WHERE id=? AND status IN ('queued','running')",
                         (status, message, message if status != 'cancelled' else None, now(), identity))
            return self._public(conn, self.db.required(conn, 'review_jobs', identity))

    def decide(self, identity, issue_id, expected_version, status, note=''):
        if type(expected_version) is not int or expected_version < 0 or status not in ('open', 'ignored') or not isinstance(note, str) or len(note) > 1000:
            raise DomainError('INVALID_INPUT', '请提供有效的审稿处理版本、状态和最多 1000 字符的备注。', 422)
        with self.db.connection(write=True) as conn:
            row = self.db.required(conn, 'review_jobs', identity)
            if row['status'] != 'completed' or not row['report_json']:
                raise DomainError('REVIEW_UNAVAILABLE', '只有完整生成的审稿报告可以标记处理状态。', 409)
            if row['decision_version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '审稿处理状态已有更新，请重新读取后核对；本次未覆盖。', 409)
            if not self._current(conn, row):
                raise DomainError('CONTEXT_CHANGED', '正文或参考资料已变化，旧报告仅供查看，请基于最新稿重新审查。', 409)
            report = json.loads(row['report_json'])
            if not any(issue['id'] == issue_id for issue in report['issues']):
                raise DomainError('REVIEW_ISSUE_NOT_FOUND', '该问题不属于这份审稿报告。', 404)
            decisions = json.loads(row['decisions_json'])
            decisions[issue_id] = {'status': status, 'note': note}
            changed = conn.execute('UPDATE review_jobs SET decisions_json=?,decision_version=decision_version+1,updated_at=? WHERE id=? AND decision_version=?',
                                   (json.dumps(decisions, ensure_ascii=False), now(), identity, expected_version))
            if changed.rowcount != 1:
                raise DomainError('VERSION_CONFLICT', '审稿处理状态在保存期间发生变化，请重新读取。', 409)
            return self._public(conn, self.db.required(conn, 'review_jobs', identity))
