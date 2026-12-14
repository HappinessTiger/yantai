"""Author-owned, versioned writing constraints; they are plans, never past facts."""
from __future__ import annotations

import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator

from .database import DomainError, now


CONSTRAINTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS work_constraints (
 work_id TEXT PRIMARY KEY REFERENCES works(id), version INTEGER NOT NULL,
 entries_json TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""


class ConstraintEntry(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    id: Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')]
    title: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    content: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    enabled: bool

    @field_validator('title', 'content')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('标题和内容不能只有空白')
        return value


class ConstraintsDocument(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    entries: list[ConstraintEntry] = Field(max_length=30)

    @model_validator(mode='after')
    def coherent(self):
        if len({entry.id for entry in self.entries}) != len(self.entries):
            raise ValueError('条目标识不能重复')
        if sum(len(entry.title) + len(entry.content) for entry in self.entries) > 16000:
            raise ValueError('设定的标题与内容合计不能超过 16000 字符')
        return self


def validated_entries(entries):
    try:
        return ConstraintsDocument.model_validate({'entries': entries}).model_dump()['entries']
    except ValidationError:
        raise DomainError('INVALID_CONSTRAINTS', '关键设定最多 30 条，标题须为 1–80 字符，内容须为 1–1000 字符且不能只有空白；条目标识须唯一，标题与内容合计最多 16000 字符，启用状态须为布尔值。', 422) from None


def constraint_context(inputs):
    snapshot = inputs.get('constraints') or {'version': 0, 'entries': []}
    return {
        '版本': snapshot['version'],
        '条目': [entry for entry in snapshot['entries'] if entry['enabled']],
        '使用边界': '这些是作者明确保存且启用的创作约束，每次生成必须遵守，其他创作要求不能默默取消这些约束；它们不是已发生的剧情。不得把未来安排或秘密自动变成人物已知事实；与确认原文冲突时不能擅自改写历史，应保留已有事实并避免扩展矛盾，交由作者裁决。',
    }


class ConstraintsStorage:
    def __init__(self, db):
        self.db = db

    def state(self, work_id, conn=None):
        if conn is None:
            with self.db.connection() as connection:
                return self.state(work_id, connection)
        self.db.required(conn, 'works', work_id)
        row = conn.execute('SELECT version,entries_json FROM work_constraints WHERE work_id=?', (work_id,)).fetchone()
        return {'work_id': work_id, 'version': row['version'] if row else 0,
                'entries': json.loads(row['entries_json']) if row else []}

    def snapshot(self, conn, work_id):
        state = self.state(work_id, conn)
        return {'version': state['version'], 'entries': [entry for entry in state['entries'] if entry['enabled']]}

    def current(self, conn, work_id, inputs):
        row = conn.execute('SELECT version FROM work_constraints WHERE work_id=?', (work_id,)).fetchone()
        current_version = row['version'] if row else 0
        return current_version == (inputs.get('constraints') or {}).get('version', 0)

    def save(self, work_id, entries, expected_version):
        if type(expected_version) is not int or expected_version < 0:
            raise DomainError('INVALID_INPUT', '请提供有效的关键设定版本号。', 422)
        entries = validated_entries(entries)
        with self.db.connection(write=True) as conn:
            state = self.state(work_id, conn)
            if state['version'] != expected_version:
                raise DomainError('VERSION_CONFLICT', '关键设定已在其他页面更新。请保留当前输入，重新读取后比较；本次未覆盖新版本。', 409)
            conn.execute('INSERT INTO work_constraints(work_id,version,entries_json,updated_at) VALUES(?,?,?,?) '
                         'ON CONFLICT(work_id) DO UPDATE SET version=excluded.version,entries_json=excluded.entries_json,updated_at=excluded.updated_at',
                         (work_id, expected_version + 1, json.dumps(entries, ensure_ascii=False), now()))
            return self.state(work_id, conn)
