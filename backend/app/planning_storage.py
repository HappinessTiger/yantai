"""只新增规划表；正文表与旧修订保持原样。所有可变指针在短事务内校验。"""
from __future__ import annotations

import json

from .database import DomainError, now, uid, idea_hash
from .planning_schema import validate_document, demo_document


PLANNING_SCHEMA = """
CREATE TABLE IF NOT EXISTS plan_revisions (
 work_id TEXT NOT NULL REFERENCES works(id), version INTEGER NOT NULL,
 document TEXT NOT NULL, source_idea_hash TEXT NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY(work_id,version)
);
CREATE TABLE IF NOT EXISTS work_plans (
 work_id TEXT PRIMARY KEY REFERENCES works(id), version INTEGER NOT NULL,
 document TEXT NOT NULL, source_idea_hash TEXT NOT NULL, confirmed_version INTEGER,
 updated_at TEXT NOT NULL,
 FOREIGN KEY(work_id,version) REFERENCES plan_revisions(work_id,version),
 FOREIGN KEY(work_id,confirmed_version) REFERENCES plan_revisions(work_id,version)
);
CREATE TABLE IF NOT EXISTS outline_revisions (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), idea TEXT NOT NULL,
 idea_hash TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS planning_jobs (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), status TEXT NOT NULL,
 stage TEXT NOT NULL, message TEXT NOT NULL, error TEXT, candidate_id TEXT,
 applied INTEGER NOT NULL DEFAULT 0, input_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_planning_job ON planning_jobs(work_id) WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS planning_candidates (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), job_id TEXT NOT NULL REFERENCES planning_jobs(id),
 document TEXT NOT NULL, base_version INTEGER NOT NULL, source_idea_hash TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS planning_failures (
 job_id TEXT PRIMARY KEY REFERENCES planning_jobs(id), raw_output TEXT NOT NULL,
 issues_json TEXT NOT NULL, created_at TEXT NOT NULL
);
"""


def _job_metadata(raw):
    inputs = json.loads(raw) if raw else {}
    if inputs.get('kind') != 'volume_expansion':
        return {'kind': 'full', 'volume_id': None, 'range_start': None, 'range_end': None}
    return {key: inputs[key] for key in ('kind', 'volume_id', 'range_start', 'range_end')}


class PlanningStorage:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def row(conn, work_id):
        row = conn.execute('SELECT * FROM work_plans WHERE work_id=?', (work_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def job_dict(row):
        inputs = json.loads(row['input_json'])
        return ({key: bool(row[key]) if key == 'applied' else row[key] for key in ('id', 'work_id', 'status', 'stage', 'message', 'error', 'candidate_id', 'applied')}
                | _job_metadata(row['input_json']) | {'instruction': inputs.get('instruction', '')})

    @staticmethod
    def candidate_dict(row):
        row = dict(row)
        return {'id': row['id'], 'work_id': row['work_id'], 'document': json.loads(row['document']), 'base_version': row['base_version'], 'source_idea_hash': row['source_idea_hash'], 'created_at': row['created_at']} | _job_metadata(row.get('job_input_json'))

    def state(self, work_id, conn=None):
        if conn is None:
            with self.db.connection() as connection:
                return self.state(work_id, connection)
        work = self.db.required(conn, 'works', work_id)
        plan = self.row(conn, work_id)
        job = conn.execute('SELECT * FROM planning_jobs WHERE work_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1', (work_id,)).fetchone()
        candidate = conn.execute("SELECT c.*,j.input_json AS job_input_json FROM planning_candidates c JOIN planning_jobs j ON j.id=c.job_id WHERE c.work_id=? AND j.status='completed' AND j.applied=0 ORDER BY c.created_at DESC,c.rowid DESC LIMIT 1", (work_id,)).fetchone()
        return {'work_id': work_id, 'version': plan['version'] if plan else 0,
                'document': json.loads(plan['document']) if plan else None,
                'source_idea_hash': plan['source_idea_hash'] if plan else None,
                'confirmed_version': plan['confirmed_version'] if plan else None,
                'stale': bool(plan and plan['source_idea_hash'] != idea_hash(work['idea'])),
                'updated_at': plan['updated_at'] if plan else None,
                'job': self.job_dict(job) if job else None, 'candidate': self.candidate_dict(candidate) if candidate else None}

    def update_outline(self, work_id, idea, expected_hash):
        with self.db.connection(write=True) as conn:
            work = self.db.required(conn, 'works', work_id)
            if idea_hash(work['idea']) != expected_hash:
                raise DomainError('VERSION_CONFLICT', '总纲已有更新，请保留本机修改并比较后保存。', 409)
            if idea == work['idea']:
                return self.db._work(conn, work_id)
            stamp = now()
            # Immutable audit history only; works.idea remains the sole editable outline.
            for text in (work['idea'], idea):
                conn.execute('INSERT INTO outline_revisions VALUES(?,?,?,?,?)', (uid(), work_id, text, idea_hash(text), stamp))
            changed = conn.execute('UPDATE works SET idea=?,setup=NULL,updated_at=? WHERE id=? AND idea=?', (idea, stamp, work_id, work['idea']))
            if changed.rowcount != 1:
                raise DomainError('VERSION_CONFLICT', '总纲在保存期间已变化。', 409)
            return self.db._work(conn, work_id)

    def _save(self, conn, work_id, document, expected_version, expected_idea_hash, kind):
        work = self.db.required(conn, 'works', work_id)
        current = self.row(conn, work_id)
        version = current['version'] if current else 0
        if version != expected_version:
            raise DomainError('VERSION_CONFLICT', '规划已有更新，请保留编辑内容并比较最新版本。', 409)
        if idea_hash(work['idea']) != expected_idea_hash:
            raise DomainError('OUTLINE_CHANGED', '总纲已有更新，请重新核对总纲后保存规划。', 409)
        encoded = json.dumps(validate_document(document), ensure_ascii=False, sort_keys=True)
        if current and current['document'] == encoded and current['source_idea_hash'] == expected_idea_hash:
            return current['version']
        new_version, stamp = version + 1, now()
        conn.execute('INSERT INTO plan_revisions VALUES(?,?,?,?,?,?)', (work_id, new_version, encoded, expected_idea_hash, kind, stamp))
        if current:
            changed = conn.execute('UPDATE work_plans SET version=?,document=?,source_idea_hash=?,updated_at=? WHERE work_id=? AND version=?',
                                   (new_version, encoded, expected_idea_hash, stamp, work_id, expected_version))
            if changed.rowcount != 1:
                raise DomainError('VERSION_CONFLICT', '规划在保存期间已变化。', 409)
        else:
            conn.execute('INSERT INTO work_plans VALUES(?,?,?,?,?,?)', (work_id, new_version, encoded, expected_idea_hash, None, stamp))
        conn.execute('UPDATE works SET updated_at=? WHERE id=?', (stamp, work_id))
        return new_version

    def save(self, work_id, document, expected_version, expected_idea_hash):
        # Validate before starting a write transaction too.
        document = validate_document(document)
        with self.db.connection(write=True) as conn:
            self._save(conn, work_id, document, expected_version, expected_idea_hash, 'edit')
            return self.state(work_id, conn)

    def confirm(self, work_id, expected_version, expected_idea_hash):
        with self.db.connection(write=True) as conn:
            work = self.db.required(conn, 'works', work_id)
            plan = self.row(conn, work_id)
            if plan is None:
                raise DomainError('PLAN_EMPTY', '请先生成或保存规划，再确认。', 409)
            if plan['version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '规划已变化，请保存并核对最新版本后确认。', 409)
            if idea_hash(work['idea']) != expected_idea_hash or plan['source_idea_hash'] != expected_idea_hash:
                raise DomainError('OUTLINE_CHANGED', '规划依据的总纲已经变化，请审改并保存规划后确认。', 409)
            conn.execute('UPDATE work_plans SET confirmed_version=?,updated_at=? WHERE work_id=? AND version=?', (expected_version, now(), work_id, expected_version))
            return self.state(work_id, conn)

    def demo(self, work_id, expected_version):
        with self.db.connection(write=True) as conn:
            work = self.db.required(conn, 'works', work_id)
            if work['source'] != 'demo' or self.row(conn, work_id) is not None or expected_version != 0:
                raise DomainError('DEMO_NOT_AVAILABLE', '固定示例图仅用于尚无规划的示例作品。', 409)
            self._save(conn, work_id, demo_document(), 0, idea_hash(work['idea']), 'demo')
            return self.state(work_id, conn)

    @staticmethod
    def confirmed_sources(conn, work_id):
        return [dict(row) for row in conn.execute('SELECT c.id AS chapter_id,c.number,c.confirmed_revision_id AS revision_id,r.title,r.content FROM chapters c JOIN revisions r ON r.id=c.confirmed_revision_id AND r.chapter_id=c.id WHERE c.work_id=? ORDER BY c.number', (work_id,))]

    def begin_job(self, work_id, expected_version, instruction, pack):
        with self.db.connection(write=True) as conn:
            work = self.db.required(conn, 'works', work_id)
            self.db.ensure_no_active_job(conn, work_id)
            plan = self.row(conn, work_id)
            version = plan['version'] if plan else 0
            if version != expected_version:
                raise DomainError('VERSION_CONFLICT', '规划已变化，请刷新后重新生成。', 409)
            sources = self.confirmed_sources(conn, work_id)
            from .memory_storage import memory_context
            memory_before = max((source['number'] for source in sources), default=0) + 1
            memories = memory_context(conn, work_id, memory_before, instruction or work['idea'][:2000])
            inputs = {'kind': 'full', 'work_id': work_id, 'idea': work['idea'], 'source_idea_hash': idea_hash(work['idea']), 'base_version': version,
                      'constraints': self.db.constraints.snapshot(conn, work_id),
                      'memory_context': memories, 'memory_before': memory_before,
                      'confirmed_version': plan['confirmed_version'] if plan else None, 'existing_document': json.loads(plan['document']) if plan else None,
                      'history': sources, 'genre': work['genre'], 'target_words': work['target_words'], 'instruction': instruction or '', 'pack': pack}
            identity, stamp = uid(), now()
            conn.execute('INSERT INTO planning_jobs(id,work_id,status,stage,message,input_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                         (identity, work_id, 'queued', 'queued', '规划任务已排队。', json.dumps(inputs, ensure_ascii=False), stamp, stamp))
            conn.execute("UPDATE works SET source='ai',updated_at=? WHERE id=?", (stamp, work_id))
            return self.job_dict(self.db.required(conn, 'planning_jobs', identity))

    def begin_expansion(self, work_id, volume_id, expected_version, chapter_count=12, instruction='', pack=None):
        if type(chapter_count) is not int or not 1 <= chapter_count <= 20:
            raise DomainError('INVALID_INPUT', '每批展开章数必须是 1–20 的整数。', 422)
        if not isinstance(instruction, str) or len(instruction) > 3000:
            raise DomainError('INVALID_INPUT', '批次展开要求最多 3000 字符。', 422)
        if type(expected_version) is not int or expected_version < 1:
            raise DomainError('INVALID_INPUT', '请提供当前规划版本号。', 422)
        with self.db.connection(write=True) as conn:
            work = self.db.required(conn, 'works', work_id)
            self.db.ensure_no_active_job(conn, work_id)
            plan = self.row(conn, work_id)
            if plan is None:
                raise DomainError('PLAN_EMPTY', '请先生成、审改并确认全书规划，再展开后续卷。', 409)
            if plan['version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '规划已有更新，请刷新后重新选择要展开的卷。', 409)
            current_hash = idea_hash(work['idea'])
            if plan['source_idea_hash'] != current_hash:
                raise DomainError('PLAN_STALE', '总纲已变化，请重新核对并确认规划后展开后续卷。', 409)
            if plan['confirmed_version'] != plan['version']:
                raise DomainError('PLAN_NOT_CONFIRMED', '请先确认当前规划版本，再展开后续卷。', 409)
            document = validate_document(json.loads(plan['document']))
            volume_index = next((index for index, volume in enumerate(document['volumes']) if volume['id'] == volume_id), None)
            if volume_index is None:
                raise DomainError('VOLUME_NOT_FOUND', '所选卷不存在于当前作品规划中。', 404)
            if volume_index == 0:
                raise DomainError('FIRST_VOLUME_COMPLETE', '首卷已经要求完整逐章规划；批次展开仅用于后续卷。', 409)
            volume = document['volumes'][volume_index]
            target_start = volume['start_chapter'] + len(volume['chapters'])
            if target_start > volume['end_chapter']:
                raise DomainError('VOLUME_ALREADY_EXPANDED', '本卷已完整展开，无需继续追加章纲。', 409)
            target_end = min(target_start + chapter_count - 1, volume['end_chapter'])
            if len(volume['chapters']) + target_end - target_start + 1 > 1000:
                raise DomainError('VOLUME_CHAPTER_LIMIT', '本批追加将超过每卷 1000 份逐章纲要上限，请减少本批章数或调整分卷范围。', 422)
            sources = self.confirmed_sources(conn, work_id)
            from .memory_storage import memory_context
            from .writing_packs import writing_pack
            memories = memory_context(conn, work_id, target_start, instruction or volume['summary'] + '\n' + volume['title'])
            inputs = {'kind': 'volume_expansion', 'volume_id': volume_id, 'range_start': target_start, 'range_end': target_end,
                      'constraints': self.db.constraints.snapshot(conn, work_id),
                      'work_id': work_id, 'idea': work['idea'], 'source_idea_hash': current_hash, 'base_version': plan['version'],
                      'confirmed_version': plan['confirmed_version'], 'existing_document': document, 'history': sources,
                      'memory_context': memories, 'memory_before': target_start, 'genre': work['genre'],
                      'target_words': work['target_words'], 'instruction': instruction, 'pack': pack or writing_pack(work['genre'])}
            identity, stamp = uid(), now()
            conn.execute('INSERT INTO planning_jobs(id,work_id,status,stage,message,input_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                         (identity, work_id, 'queued', 'queued', f'后续卷第 {target_start}–{target_end} 章展开任务已排队。', json.dumps(inputs, ensure_ascii=False), stamp, stamp))
            conn.execute("UPDATE works SET source='ai',updated_at=? WHERE id=?", (stamp, work_id))
            return self.job_dict(self.db.required(conn, 'planning_jobs', identity))

    def job(self, identity, public=True):
        with self.db.connection() as conn:
            row = self.db.required(conn, 'planning_jobs', identity)
            return self.job_dict(row) if public else row

    def progress(self, identity, stage, message):
        with self.db.connection(write=True) as conn:
            changed = conn.execute("UPDATE planning_jobs SET status='running',stage=?,message=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (stage, message, now(), identity))
            return changed.rowcount == 1

    def terminate(self, identity, status, message):
        with self.db.connection(write=True) as conn:
            conn.execute("UPDATE planning_jobs SET status=?,stage=?,message=?,error=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (status, status, message, message if status in ('failed', 'interrupted') else None, now(), identity))
            return self.job_dict(self.db.required(conn, 'planning_jobs', identity))

    def fail_validation(self, identity, raw_output, issues, message):
        """Keep a bounded local diagnostic without promoting invalid output to a plan."""
        with self.db.connection(write=True) as conn:
            job = self.db.required(conn, 'planning_jobs', identity)
            if job['status'] not in ('queued', 'running'):
                return False
            stamp = now()
            conn.execute('INSERT OR REPLACE INTO planning_failures VALUES(?,?,?,?)',
                         (identity, raw_output[:100000], json.dumps(issues[:20], ensure_ascii=False), stamp))
            conn.execute("UPDATE planning_jobs SET status='failed',stage='failed',message=?,error=?,updated_at=? WHERE id=? AND status IN ('queued','running')",
                         (message, message, stamp, identity))
            return True

    def diagnostics(self, identity):
        with self.db.connection() as conn:
            self.db.required(conn, 'planning_jobs', identity)
            result = conn.execute('SELECT raw_output,issues_json FROM planning_failures WHERE job_id=?', (identity,)).fetchone()
            return {'available': bool(result), 'issues': json.loads(result['issues_json']) if result else [],
                    'raw_output': result['raw_output'] if result else None}

    def sources_current(self, conn, inputs):
        work = self.db.required(conn, 'works', inputs['work_id'])
        if not self.db.constraints.current(conn, inputs['work_id'], inputs):
            return False
        if idea_hash(work['idea']) != inputs['source_idea_hash']:
            return False
        if inputs.get('memory_context'):
            from .memory_storage import context_signature
            if inputs['memory_context']['signature'] != context_signature(conn, inputs['work_id'], inputs['memory_before']):
                return False
        else:
            from .memory_storage import memory_context
            before = max((source['number'] for source in inputs['history']), default=0) + 1
            if memory_context(conn, inputs['work_id'], before, '')['available_chapters']:
                # Older candidates predate reviewed memory and must be reconsidered.
                return False
        plan = self.row(conn, inputs['work_id'])
        if (plan['version'] if plan else 0) != inputs['base_version'] or (plan['confirmed_version'] if plan else None) != inputs['confirmed_version']:
            return False
        expected = [(row['chapter_id'], row['revision_id']) for row in inputs['history']]
        current = [(row['chapter_id'], row['revision_id']) for row in self.confirmed_sources(conn, inputs['work_id'])]
        return expected == current

    def finish(self, identity, document):
        with self.db.connection(write=True) as conn:
            job = self.db.required(conn, 'planning_jobs', identity)
            if job['status'] not in ('queued', 'running'):
                return False
            inputs = json.loads(job['input_json'])
            if inputs.get('kind') == 'volume_expansion':
                from .volume_expansion import enforce_expansion
                document = enforce_expansion(inputs, document)
            else:
                document = validate_document(document)
            encoded = json.dumps(document, ensure_ascii=False, sort_keys=True)
            candidate_id, stamp = uid(), now()
            conn.execute('INSERT INTO planning_candidates VALUES(?,?,?,?,?,?,?)', (candidate_id, job['work_id'], identity, encoded, inputs['base_version'], inputs['source_idea_hash'], stamp))
            current = self.sources_current(conn, inputs)
            applied = False
            if inputs.get('kind') != 'volume_expansion' and inputs['base_version'] == 0 and current:
                self._save(conn, job['work_id'], document, 0, inputs['source_idea_hash'], 'ai_draft')
                applied = True
            message = '路线图与地图已生成并保存为待审规划，请编辑核对后确认。' if applied else '新规划已作为候选保存，请比较后决定是否采用。'
            if inputs.get('kind') == 'volume_expansion':
                message = f'第 {inputs["range_start"]}–{inputs["range_end"]} 章已展开为规划候选；已有规划和正文未变，请比较后采用并重新确认。'
            if not current:
                message = '规划已生成，但关键设定、总纲、规划、作品记忆或确认正文已变化；候选仅供查看，请基于最新资料重新生成。'
            conn.execute("UPDATE planning_jobs SET status='completed',stage='completed',message=?,candidate_id=?,applied=?,updated_at=? WHERE id=?", (message, candidate_id, int(applied), stamp, identity))
            return True

    def candidate(self, identity):
        with self.db.connection() as conn:
            row = conn.execute('SELECT c.*,j.input_json AS job_input_json FROM planning_candidates c JOIN planning_jobs j ON j.id=c.job_id WHERE c.id=?', (identity,)).fetchone()
            if row is None:
                raise DomainError('NOT_FOUND', '规划候选不存在，请刷新列表。', 404)
            return self.candidate_dict(row)

    def apply(self, identity, expected_version):
        with self.db.connection(write=True) as conn:
            candidate = self.db.required(conn, 'planning_candidates', identity)
            job = self.db.required(conn, 'planning_jobs', candidate['job_id'])
            plan = self.row(conn, candidate['work_id'])
            if job['status'] != 'completed':
                raise DomainError('CANDIDATE_UNAVAILABLE', '规划任务未完整完成，不能采用。', 409)
            if (plan['version'] if plan else 0) != expected_version or candidate['base_version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '候选依据的规划版本已变化，请比较或复制，不可覆盖新稿。', 409)
            inputs = json.loads(job['input_json'])
            if not self.sources_current(conn, inputs):
                raise DomainError('CONTEXT_CHANGED', '关键设定、总纲、规划、作品记忆或确认正文已变化，请重新生成规划。', 409)
            document = json.loads(candidate['document'])
            if inputs.get('kind') == 'volume_expansion':
                from .volume_expansion import enforce_expansion
                document = enforce_expansion(inputs, document)
            self._save(conn, candidate['work_id'], document, expected_version, candidate['source_idea_hash'], 'volume_expansion' if inputs.get('kind') == 'volume_expansion' else 'candidate')
            conn.execute('UPDATE planning_jobs SET applied=1,updated_at=? WHERE id=?', (now(), job['id']))
            return self.state(candidate['work_id'], conn)

    def prose_basis(self, conn, work):
        plan = self.row(conn, work['id'])
        if not plan:
            return {'plan_version': 0, 'confirmed_plan_version': None, 'plan_document': None}
        if plan['source_idea_hash'] != idea_hash(work['idea']):
            raise DomainError('PLAN_STALE', '总纲已变化，请审改、保存并确认规划后生成正文。', 409)
        if plan['version'] != plan['confirmed_version']:
            raise DomainError('PLAN_NOT_CONFIRMED', '请先确认当前规划，再生成正文。', 409)
        revision = conn.execute('SELECT * FROM plan_revisions WHERE work_id=? AND version=?', (work['id'], plan['confirmed_version'])).fetchone()
        if revision is None:
            raise DomainError('PLAN_NOT_CONFIRMED', '已确认规划不可用，请重新核对规划。', 409)
        return {'plan_version': plan['version'], 'confirmed_plan_version': plan['confirmed_version'], 'plan_document': json.loads(revision['document'])}
