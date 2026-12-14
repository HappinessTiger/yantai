"""Strict review reports whose quotations are anchored to frozen local sources."""
from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator

from .database import DomainError


Quote = Annotated[str, StringConstraints(min_length=1, max_length=1000)]


class ReviewSpan(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    quote: Quote
    occurrence: int = Field(ge=1, le=30000)

    @field_validator('quote')
    @classmethod
    def nonempty_quote(cls, value):
        if not value.strip():
            raise ValueError('引用不能只有空白')
        return value


class ReviewCitation(ReviewSpan):
    source_id: Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r'^[A-Za-z0-9_-]+$')]


class ReviewFinding(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    category: Literal['conflict', 'question', 'style']
    severity: Literal['high', 'medium', 'low']
    title: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    suggestion: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    target: ReviewSpan
    citations: list[ReviewCitation] = Field(max_length=4)

    @field_validator('title', 'explanation', 'suggestion')
    @classmethod
    def nonempty_text(cls, value):
        if not value.strip():
            raise ValueError('说明不能只有空白')
        return value

    @model_validator(mode='after')
    def conflict_has_evidence(self):
        if self.category == 'conflict' and not self.citations:
            raise ValueError('疑似冲突必须给出对照出处')
        return self


class ReviewDocument(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    summary: str = Field(max_length=1500)
    issues: list[ReviewFinding] = Field(max_length=20)


def _span(text, quote, occurrence):
    """Count overlapping matches, using Python's Unicode code point positions."""
    position = -1
    for _ in range(occurrence):
        position = text.find(quote, position + 1)
        if position < 0:
            raise DomainError('REVIEW_EVIDENCE_INVALID', '审稿结果包含无法在所提供资料中定位的原文引用或重复次数；本次报告未保存为有效结果，请手动重试。', 422)
    return position, position + len(quote)


def validate_report(value, sources):
    try:
        document = ReviewDocument.model_validate(value).model_dump()
    except (ValidationError, TypeError, ValueError):
        raise DomainError('INVALID_REVIEW_REPORT', '审稿结果的格式、类别或长度不符合要求，疑似冲突必须附对照出处；本次未生成有效报告，请手动重试。', 422) from None
    catalog = {source['id']: source for source in sources}
    if 'draft' not in catalog or len(catalog) != len(sources):
        raise DomainError('REVIEW_SOURCE_INVALID', '审稿来源快照不可用，请重新发起审稿。', 409)
    findings = []
    for index, item in enumerate(document['issues']):
        target = item['target']
        start, end = _span(catalog['draft']['text'], target['quote'], target['occurrence'])
        citations = []
        for citation in item['citations']:
            source = catalog.get(citation['source_id'])
            if source is None:
                raise DomainError('REVIEW_EVIDENCE_INVALID', '审稿结果引用了未提供的资料；本次报告未保存为有效结果，请手动重试。', 422)
            source_start, source_end = _span(source['text'], citation['quote'], citation['occurrence'])
            citations.append({'source_id': source['id'], 'quote': citation['quote'], 'start': source_start, 'end': source_end})
        if item['category'] == 'conflict' and not any(citation['source_id'] != 'draft' or (citation['start'], citation['end']) != (start, end) for citation in citations):
            raise DomainError('REVIEW_EVIDENCE_INVALID', '疑似冲突必须提供另一个可对照的出处，不能只重复引用问题片段本身；本次未生成有效报告。', 422)
        findings.append({key: item[key] for key in ('category', 'severity', 'title', 'explanation', 'suggestion')} | {
            'id': f'issue_{index + 1}', 'start': start, 'end': end, 'quote': target['quote'],
            'citations': citations, 'status': 'open', 'note': '',
        })
    return {'summary': document['summary'], 'issues': findings}


def parse_report(raw, sources):
    if isinstance(raw, str):
        if len(raw) > 150000:
            raise DomainError('INVALID_REVIEW_REPORT', '审稿响应超过本地长度限制，未生成有效报告。', 422)
        value = raw.strip()
        if value.startswith('```') and value.endswith('```'):
            value = value.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            raise DomainError('INVALID_REVIEW_REPORT', '审稿结果不是完整有效的 JSON，未生成有效报告；请手动重试。', 422) from None
    else:
        value = raw
    return validate_report(value, sources)
