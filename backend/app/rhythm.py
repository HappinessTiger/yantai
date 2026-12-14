"""Saved chapter measurements and author-reviewed rhythm annotations."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .database import DomainError


RHYTHM_SCHEMA = """
CREATE TABLE IF NOT EXISTS chapter_rhythm (
 chapter_id TEXT PRIMARY KEY REFERENCES chapters(id),
 version INTEGER NOT NULL, draft_version INTEGER NOT NULL,
 conflict INTEGER, payoff TEXT, hook TEXT, climax TEXT, note TEXT NOT NULL
);
"""

# Use the same whitespace characters as the editor's JavaScript /\s/ count.
_WHITESPACE = re.compile(r'[\t-\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+')


class RhythmInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_version: int = Field(ge=0)
    expected_draft_version: int = Field(ge=1)
    conflict: int | None = Field(default=None, ge=0, le=5)
    payoff: Literal['none', 'comeback', 'growth', 'reveal', 'emotion', 'other'] | None = None
    hook: Literal['none', 'suspense', 'crisis', 'reversal', 'goal', 'emotion', 'other'] | None = None
    climax: Literal['minor', 'major'] | None = None
    note: str = Field(default='', max_length=600)


_CHAPTER_RHYTHM = '''
    SELECT c.id,c.number,c.title,c.content,c.draft_version,
           c.confirmed_revision_id IS NOT NULL AND c.confirmed_draft_version=c.draft_version AS confirmed,
           r.version AS annotation_version,r.draft_version AS annotation_draft_version,
           r.conflict,r.payoff,r.hook,r.climax,r.note
    FROM chapters c LEFT JOIN chapter_rhythm r ON r.chapter_id=c.id WHERE c.work_id=?
'''


def _public(row):
    annotation = None
    if row['annotation_version'] is not None:
        annotation = {key: row[key] for key in ('conflict', 'payoff', 'hook', 'climax', 'note')}
        annotation.update(version=row['annotation_version'], draft_version=row['annotation_draft_version'])
    return {key: row[key] for key in ('id', 'number', 'title', 'draft_version')} | {
        'word_count': len(_WHITESPACE.sub('', row['content'])),
        'confirmed': bool(row['confirmed']), 'annotation': annotation,
    }


def rhythm_board(db, work_id):
    with db.connection() as conn:
        conn.execute('BEGIN')
        work = db.required(conn, 'works', work_id)
        chapters = [_public(row) for row in conn.execute(_CHAPTER_RHYTHM + ' ORDER BY c.number', (work_id,))]
        return {'work_id': work_id, 'target_words': work['target_words'], 'chapters': chapters}


def save_rhythm(db, work_id, chapter_id, payload):
    with db.connection(write=True) as conn:
        row = conn.execute(_CHAPTER_RHYTHM + ' AND c.id=?', (work_id, chapter_id)).fetchone()
        if row is None:
            raise DomainError('NOT_FOUND', '此章节不在当前作品中。', 404)
        if (row['annotation_version'] or 0) != payload.expected_version:
            raise DomainError('RHYTHM_VERSION_CONFLICT', '节奏标记已在其他页面更新。请刷新看板并核对最新标记。', 409)
        if row['draft_version'] != payload.expected_draft_version:
            raise DomainError('RHYTHM_DRAFT_CHANGED', '正文版本已更新。请刷新看板，对照最新正文后再保存标记。', 409)
        if not _WHITESPACE.sub('', row['content']):
            raise DomainError('EMPTY_CHAPTER', '请先写入并保存正文，再标记节奏。', 422)
        conn.execute('''
            INSERT INTO chapter_rhythm(chapter_id,version,draft_version,conflict,payoff,hook,climax,note)
            VALUES (:chapter_id,:version,:draft_version,:conflict,:payoff,:hook,:climax,:note)
            ON CONFLICT(chapter_id) DO UPDATE SET version=excluded.version,draft_version=excluded.draft_version,
                conflict=excluded.conflict,payoff=excluded.payoff,hook=excluded.hook,climax=excluded.climax,note=excluded.note
        ''', payload.model_dump() | {'chapter_id': chapter_id, 'version': payload.expected_version + 1,
                                    'draft_version': payload.expected_draft_version})
        saved = conn.execute(_CHAPTER_RHYTHM + ' AND c.id=?', (work_id, chapter_id)).fetchone()
        return _public(saved)
