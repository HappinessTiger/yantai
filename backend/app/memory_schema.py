"""Author-reviewed chapter memory, with exact quotations from its confirmed source."""
from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from .database import DomainError


class MemoryEntry(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    kind: Literal['character', 'event', 'item', 'knowledge', 'foreshadow']
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    detail: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=700)]
    # Keep the quotation byte-for-byte: trimming would change the claimed evidence.
    evidence: Annotated[str, StringConstraints(min_length=1, max_length=500)]

    @field_validator('evidence')
    @classmethod
    def meaningful_evidence(cls, value):
        if not value.strip():
            raise PydanticCustomError('memory_empty_evidence', '证据不能只有空白字符')
        return value


class MemoryDocument(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    summary: Annotated[str, StringConstraints(max_length=1600)]
    entries: list[MemoryEntry] = Field(max_length=32)

    @model_validator(mode='after')
    def nonempty_document(self):
        if not self.summary.strip() and not self.entries:
            raise PydanticCustomError('memory_empty_document', '摘要和记忆条目不能同时为空')
        return self


def validate_document(value, source_text: str | None = None):
    document = value if isinstance(value, MemoryDocument) else MemoryDocument.model_validate(value)
    if source_text is not None:
        for index, entry in enumerate(document.entries):
            if entry.evidence not in source_text:
                raise DomainError('MEMORY_EVIDENCE_INVALID', f'第 {index + 1} 条记忆的证据不是本章确认原文中的完整连续片段，请原样引用后保存。', 422)
    return document.model_dump()


def parse_document(raw: str, source_text: str | None = None):
    value = raw.strip()
    if value.startswith('```') and value.endswith('```'):
        value = value.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    return validate_document(json.loads(value), source_text)


def safe_validation_message(exc):
    """Show only trusted field names and numeric positions, never returned model text."""
    if isinstance(exc, json.JSONDecodeError):
        return f'记忆 JSON 语法错误：第 {exc.lineno} 行，第 {exc.colno} 列，请检查引号、逗号和括号。'
    if not isinstance(exc, ValidationError):
        return '记忆文档格式不符合要求。'
    labels = {'summary': '摘要', 'entries': '记忆条目', 'kind': '类别', 'subject': '主体', 'detail': '内容', 'evidence': '原文证据'}
    fixed = {
        'missing': '缺少必填字段', 'extra_forbidden': '不能包含额外字段',
        'model_type': '应为 JSON 对象', 'list_type': '应为数组', 'string_type': '应为文本',
        'literal_error': '类别只能是 character、event、item、knowledge 或 foreshadow',
        'memory_empty_evidence': '原文证据不能只有空白',
        'memory_empty_document': '摘要和记忆条目不能同时为空',
    }
    errors = exc.errors(include_url=False, include_context=True, include_input=False)
    messages = []
    for error in errors[:3]:
        location = error.get('loc') or ()
        parts = []
        for part in location:
            if type(part) is int and 0 <= part <= 100000:
                parts.append(f'第 {part + 1} 条')
            else:
                parts.append(labels.get(part, '额外字段') if isinstance(part, str) else '字段')
        label = ' / '.join(parts) or '记忆文档'
        code, context = error['type'], error.get('ctx') or {}
        detail = fixed.get(code, '字段格式不符合要求')
        if code in ('string_too_long', 'too_long', 'string_too_short', 'too_short'):
            minimum = code in ('string_too_short', 'too_short')
            limit = context.get('min_length' if minimum else 'max_length')
            if type(limit) is int and 0 <= limit <= 200000:
                unit = '字符' if code.startswith('string_') else '项'
                detail = f'{"至少需要" if minimum else "最多允许"} {limit} {unit}'
        messages.append(f'{label}：{detail}')
    suffix = '；请先修正以上项目，再检查其余问题' if len(errors) > 3 else ''
    return '；'.join(messages) + suffix + '。'
