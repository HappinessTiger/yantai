"""FastAPI 入口：uvicorn app.main:app --host 127.0.0.1。"""
from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path
import sqlite3
from typing import Annotated, Literal
from urllib.parse import urlsplit, quote

from fastapi import FastAPI, Request, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .database import Database, DomainError
from .generation import GenerationService
from .planning import PlanningService
from .planning_schema import PlanDocument
from .memory import MemoryService
from .memory_schema import MemoryDocument
from .rewrite import RewriteService
from .covers import CoverService
from .image_provider import ImageProvider, require_image_settings, MAX_IMAGE_BYTES
from .constraints import ConstraintsDocument
from .review import ReviewService
from .foreshadowing import ThreadPlan, ThreadUpdate, ThreadEvidence, ThreadEventInput
from .work_search import search_work
from .rhythm import RhythmInput, rhythm_board, save_rhythm
from .provider import OpenAIProvider, ProviderError, require_settings, validate_base_url
from .writing_packs import writing_pack, DEMO_SETUP, DEMO_CONTENT


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class SettingsInput(Input):
    base_url: str = Field(max_length=2000)
    model: str = Field(max_length=200)
    api_key: str | None = Field(default=None, max_length=4000)

    @field_validator('base_url')
    @classmethod
    def check_url(cls, value):
        return validate_base_url(value)

    @field_validator('model', 'api_key')
    @classmethod
    def trim(cls, value):
        if value is not None and ('\r' in value or '\n' in value):
            raise ValueError('不能包含换行')
        return value.strip() if value is not None else value


class WorkInput(Input):
    idea: Annotated[str, StringConstraints(min_length=1, max_length=30000)]
    genre: Literal['通用', '玄幻', '武侠', '都市', '悬疑'] = '通用'
    target_words: int = Field(default=2000, ge=500, le=5000)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None

    @field_validator('idea')
    @classmethod
    def nonempty_idea(cls, value):
        if not value.strip():
            raise ValueError('总纲不能为空')
        return value


IdeaHash = Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{64}$')]


class OutlineInput(Input):
    idea: Annotated[str, StringConstraints(min_length=1, max_length=30000)]
    expected_hash: IdeaHash

    @field_validator('idea')
    @classmethod
    def nonempty_idea(cls, value):
        if not value.strip():
            raise ValueError('总纲不能为空')
        return value


class PlanVersionInput(Input):
    expected_version: int = Field(ge=0)


class PlanSaveInput(PlanVersionInput):
    document: PlanDocument
    expected_idea_hash: IdeaHash


class PlanConfirmInput(PlanVersionInput):
    expected_idea_hash: IdeaHash


class PlanningJobInput(PlanVersionInput):
    work_id: str = Field(min_length=1, max_length=100)
    instruction: str = Field(default='', max_length=10000)


class VolumeExpansionInput(PlanVersionInput):
    work_id: str = Field(min_length=1, max_length=100)
    volume_id: Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')]
    chapter_count: int = Field(default=12, ge=1, le=20)
    instruction: str = Field(default='', max_length=3000)


class CoverJobInput(PlanVersionInput):
    work_id: str = Field(min_length=1, max_length=100)
    instruction: str = Field(default='', max_length=3000)


class VersionInput(Input):
    expected_version: int = Field(ge=1)


class ChapterInput(VersionInput):
    content: str = Field(max_length=200000)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None


class RestoreInput(VersionInput):
    revision_id: str = Field(min_length=1, max_length=100)


class GenerationInput(Input):
    work_id: str = Field(min_length=1, max_length=100)
    operation: Literal['first', 'regenerate', 'next']
    chapter_id: str | None = Field(default=None, max_length=100)
    instruction: str = Field(default='', max_length=10000)
    context_token: IdeaHash | None = None


class ConstraintsInput(ConstraintsDocument):
    expected_version: int = Field(ge=0)


class MemoryJobInput(Input):
    chapter_id: str = Field(min_length=1, max_length=100)
    expected_version: int = Field(ge=0)
    expected_revision_id: str = Field(min_length=1, max_length=100)
    expected_basis_hash: IdeaHash


class MemorySaveInput(Input):
    document: MemoryDocument
    expected_version: int = Field(ge=0)
    source_revision_id: str = Field(min_length=1, max_length=100)
    expected_basis_hash: IdeaHash
    job_id: str | None = Field(default=None, min_length=1, max_length=100)


class RewriteInput(Input):
    chapter_id: str = Field(min_length=1, max_length=100)
    expected_version: int = Field(ge=1)
    start: int = Field(ge=0, le=200000)
    end: int = Field(ge=1, le=200000)
    selected_text: Annotated[str, StringConstraints(min_length=1, max_length=6000)]
    instruction: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]


class RewriteApplyInput(VersionInput):
    replacement: str | None = Field(default=None, min_length=1, max_length=12000)


class ReviewInput(VersionInput):
    chapter_id: str = Field(min_length=1, max_length=100)
    instruction: str = Field(default='', max_length=2000)


class ReviewDecisionInput(Input):
    expected_version: int = Field(ge=0)
    status: Literal['open', 'ignored']
    note: str = Field(default='', max_length=1000)


def local_host(value):
    try:
        parsed = urlsplit('http://' + value)
        _ = parsed.port
        return parsed.hostname in ('localhost', '127.0.0.1', '::1') and not parsed.username and not parsed.password and not parsed.path and not parsed.query and not parsed.fragment
    except ValueError:
        return False


def create_app(data_dir=None, provider_factory=OpenAIProvider, image_provider_factory=ImageProvider):
    directory = Path(data_dir or os.environ.get('FICTION_DATA_DIR', Path(__file__).resolve().parents[2] / 'data'))
    db = Database(directory)
    service = GenerationService(db, provider_factory)
    planning_service = PlanningService(db, provider_factory)
    memory_service = MemoryService(db, provider_factory)
    rewrite_service = RewriteService(db, provider_factory)
    cover_service = CoverService(db, image_provider_factory)
    review_service = ReviewService(db, provider_factory)

    @asynccontextmanager
    async def lifespan(_app):
        db.initialize()
        yield
        await service.close()
        await planning_service.close()
        await memory_service.close()
        await rewrite_service.close()
        await cover_service.close()
        await review_service.close()

    app = FastAPI(title='砚台 · 本地写作 API', lifespan=lifespan)
    app.state.db = db
    app.state.generations = service
    app.state.planning = planning_service
    app.state.memories = memory_service
    app.state.rewrites = rewrite_service
    app.state.covers = cover_service
    app.state.reviews = review_service
    app.add_middleware(CORSMiddleware, allow_origins=['http://localhost:5173', 'http://127.0.0.1:5173'], allow_methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'], allow_headers=['Content-Type'])

    @app.middleware('http')
    async def local_access(request: Request, call_next):
        host = request.headers.get('host', '')
        if not local_host(host):
            return JSONResponse({'code': 'LOCAL_ONLY', 'message': '此应用仅允许从本机访问。'}, status_code=403)
        origin = request.headers.get('origin')
        allowed = {f'{request.url.scheme}://{host}', 'http://localhost:5173', 'http://127.0.0.1:5173'}
        if origin and origin not in allowed:
            return JSONResponse({'code': 'ORIGIN_DENIED', 'message': '请求来源不属于本地写作界面。'}, status_code=403)
        if request.headers.get('sec-fetch-site') == 'cross-site' and origin not in allowed:
            return JSONResponse({'code': 'ORIGIN_DENIED', 'message': '拒绝来自其他站点的请求。'}, status_code=403)
        return await call_next(request)

    @app.exception_handler(DomainError)
    async def domain_error(_request, exc):
        return JSONResponse({'code': exc.code, 'message': exc.message}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        # Pydantic error details can echo the API key input: never return them.
        return JSONResponse({'code': 'INVALID_INPUT', 'message': '输入格式或长度不符合要求，请检查必填项、字数和版本。'}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request, exc):
        messages = {404: ('NOT_FOUND', '接口或内容不存在。'), 405: ('METHOD_NOT_ALLOWED', '该接口不支持此请求方法。')}
        code, message = messages.get(exc.status_code, ('REQUEST_FAILED', '请求无法处理，请检查操作后重试。'))
        return JSONResponse({'code': code, 'message': message}, status_code=exc.status_code)

    @app.exception_handler(sqlite3.Error)
    async def database_error(_request, _exc):
        return JSONResponse({'code': 'STORAGE_ERROR', 'message': '本地数据暂时无法保存，请保留输入并检查数据目录。'}, status_code=503)

    @app.exception_handler(Exception)
    async def unexpected_error(_request, _exc):
        return JSONResponse({'code': 'INTERNAL_ERROR', 'message': '本地服务暂时无法完成操作，请保留输入后重试。'}, status_code=500)

    @app.get('/api/health')
    def health():
        return {'status': 'ok'}

    @app.get('/api/settings')
    def get_settings():
        return db.settings()

    @app.put('/api/settings')
    def put_settings(payload: SettingsInput):
        fields = payload.model_dump(exclude_unset=True)
        if fields.get('api_key', '') is None:
            raise DomainError('INVALID_INPUT', '密钥请填写字符串；留空字符串表示清除，省略字段表示保留。', 422)
        return db.save_settings(fields)

    @app.post('/api/settings/test')
    async def test_settings():
        settings = db.settings(public=False)
        try:
            require_settings(settings)
            await provider_factory(settings).test()
            return {'ok': True, 'message': '模型连接成功，已收到完整测试响应。'}
        except DomainError as exc:
            return {'ok': False, 'message': exc.message}
        except ProviderError as exc:
            return {'ok': False, 'message': exc.message}
        except Exception:
            return {'ok': False, 'message': '模型连接测试失败，请检查地址、模型和密钥。'}

    @app.get('/api/cover-settings')
    def cover_settings():
        return db.covers.settings()

    @app.put('/api/cover-settings')
    def save_cover_settings(payload: SettingsInput):
        fields = payload.model_dump()
        if fields['api_key'] is None:
            fields.pop('api_key')
        return db.covers.save_settings(fields)

    @app.get('/api/works/{identity}/cover')
    def cover_state(identity: str):
        return db.covers.state(identity)

    @app.put('/api/works/{identity}/cover')
    async def upload_cover(identity: str, request: Request, expected_version: int = Query(ge=0)):
        mime = request.headers.get('content-type', '').split(';', 1)[0].lower()
        if mime not in ('image/png', 'image/jpeg', 'image/webp', 'application/octet-stream'):
            raise DomainError('INVALID_COVER_FORMAT', '请选择 PNG、JPEG 或 WebP 图片。', 422)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_IMAGE_BYTES:
                raise DomainError('COVER_TOO_LARGE', '封面图片最多 10 MiB，请压缩后再上传。', 413)
            data.extend(chunk)
        return await run_in_threadpool(db.covers.upload, identity, expected_version, bytes(data))

    @app.delete('/api/works/{identity}/cover')
    def remove_cover(identity: str, payload: PlanVersionInput):
        return db.covers.remove(identity, payload.expected_version)

    @app.get('/api/cover-assets/{identity}')
    def cover_asset(identity: str):
        asset = db.covers.asset(identity)
        return Response(content=asset['content'], media_type='image/jpeg', headers={
            'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, max-age=86400, immutable',
            'Content-Disposition': 'inline',
        })

    @app.post('/api/cover-jobs')
    async def start_cover(payload: CoverJobInput):
        settings = db.covers.settings(public=False)
        require_image_settings(settings)
        job = db.covers.begin(payload.work_id, payload.expected_version, payload.instruction)
        cover_service.start(job, settings)
        return job

    @app.get('/api/cover-jobs/{identity}')
    def get_cover_job(identity: str):
        return db.covers.job(identity)

    @app.post('/api/cover-jobs/{identity}/cancel')
    async def cancel_cover(identity: str):
        return cover_service.cancel(identity)

    @app.post('/api/cover-jobs/{identity}/apply')
    def apply_cover(identity: str, payload: PlanVersionInput):
        return db.covers.apply(identity, payload.expected_version)

    @app.get('/api/works')
    def list_works():
        return {'works': db.list_works()}

    @app.post('/api/works')
    def create_work(payload: WorkInput):
        return db.create_work(**payload.model_dump())

    @app.post('/api/works/demo')
    def demo():
        return db.create_work('旧书店店员收到一封写着明日日期的信。', genre='悬疑', title='雨夜来信 · 示例', source='demo', content=DEMO_CONTENT, setup=DEMO_SETUP)

    @app.get('/api/works/{identity}')
    def get_work(identity: str):
        return db.get_work(identity)

    @app.get('/api/works/{identity}/constraints')
    def get_constraints(identity: str):
        return db.constraints.state(identity)

    @app.get('/api/works/{identity}/search')
    def find_in_work(identity: str, q: Annotated[str, Query(min_length=1, max_length=100)],
                     category: Literal['all', 'manuscript', 'outline', 'constraints', 'memory', 'foreshadowing'] = 'all',
                     confirmed_only: bool = False, offset: Annotated[int, Query(ge=0, le=100_000_000)] = 0):
        return search_work(db, identity, q, category, confirmed_only, offset)

    @app.get('/api/works/{identity}/chapters/{chapter_id}')
    def get_work_chapter(identity: str, chapter_id: str):
        return db.get_chapter(chapter_id, work_id=identity)

    @app.get('/api/works/{identity}/rhythm')
    def get_rhythm(identity: str):
        return rhythm_board(db, identity)

    @app.put('/api/works/{identity}/rhythm/{chapter_id}')
    def put_rhythm(identity: str, chapter_id: str, payload: RhythmInput):
        return save_rhythm(db, identity, chapter_id, payload)

    @app.put('/api/works/{identity}/constraints')
    def save_constraints(identity: str, payload: ConstraintsInput):
        return db.constraints.save(identity, [entry.model_dump() for entry in payload.entries], payload.expected_version)

    @app.get('/api/works/{identity}/foreshadowing')
    def list_threads(identity: str, selected_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None):
        return db.foreshadowing.state(identity, selected_id)

    @app.post('/api/works/{identity}/foreshadowing', status_code=201)
    def create_thread(identity: str, payload: ThreadPlan):
        return db.foreshadowing.create(identity, payload)

    @app.get('/api/works/{identity}/foreshadowing/sources/{chapter_id}')
    def read_confirmed_thread_source(identity: str, chapter_id: str, revision_id: Annotated[str, Query(min_length=1, max_length=100)]):
        return db.foreshadowing.confirmed_source(identity, chapter_id, revision_id)

    @app.put('/api/works/{identity}/foreshadowing/{thread_id}')
    def update_thread(identity: str, thread_id: str, payload: ThreadUpdate):
        return db.foreshadowing.update(identity, thread_id, payload)

    @app.post('/api/works/{identity}/foreshadowing/{thread_id}/events', status_code=201)
    def record_thread_event(identity: str, thread_id: str, payload: ThreadEventInput):
        return db.foreshadowing.append(identity, thread_id, payload)

    @app.put('/api/works/{identity}/foreshadowing/{thread_id}/events/{event_id}')
    def revise_thread_event(identity: str, thread_id: str, event_id: str, payload: ThreadEvidence):
        return db.foreshadowing.revise(identity, thread_id, event_id, payload)

    @app.post('/api/works/{identity}/foreshadowing/{thread_id}/events/{event_id}/undo')
    def undo_thread_event(identity: str, thread_id: str, event_id: str, payload: VersionInput):
        return db.foreshadowing.undo(identity, thread_id, event_id, payload.expected_version)

    @app.get('/api/works/{identity}/foreshadowing/{thread_id}/events/{event_id}/source')
    def read_thread_source(identity: str, thread_id: str, event_id: str):
        return db.foreshadowing.source(identity, thread_id, event_id)

    @app.patch('/api/works/{identity}/outline')
    def update_outline(identity: str, payload: OutlineInput):
        return db.plans.update_outline(identity, payload.idea, payload.expected_hash)

    @app.get('/api/works/{identity}/plan')
    def get_plan(identity: str):
        return db.plans.state(identity)

    @app.put('/api/works/{identity}/plan')
    def save_plan(identity: str, payload: PlanSaveInput):
        return db.plans.save(identity, payload.document.model_dump(), payload.expected_version, payload.expected_idea_hash)

    @app.post('/api/works/{identity}/plan/confirm')
    def confirm_plan(identity: str, payload: PlanConfirmInput):
        return db.plans.confirm(identity, payload.expected_version, payload.expected_idea_hash)

    @app.post('/api/works/{identity}/plan/demo')
    def demo_plan(identity: str, payload: PlanVersionInput):
        return db.plans.demo(identity, payload.expected_version)

    @app.post('/api/planning-jobs')
    async def start_planning(payload: PlanningJobInput):
        settings = db.settings(public=False)
        require_settings(settings)
        work = db.get_work(payload.work_id)
        job = db.plans.begin_job(work['id'], payload.expected_version, payload.instruction, writing_pack(work['genre']))
        planning_service.start(job, settings)
        return job

    @app.post('/api/volume-expansion-jobs')
    async def start_volume_expansion(payload: VolumeExpansionInput):
        settings = db.settings(public=False)
        require_settings(settings)
        work = db.get_work(payload.work_id)
        job = db.plans.begin_expansion(work['id'], payload.volume_id, payload.expected_version,
                                       payload.chapter_count, payload.instruction, writing_pack(work['genre']))
        planning_service.start(job, settings)
        return job

    @app.get('/api/planning-jobs/{identity}')
    def get_planning_job(identity: str):
        return db.plans.job(identity)

    @app.get('/api/planning-jobs/{identity}/diagnostics')
    def get_planning_diagnostics(identity: str):
        return db.plans.diagnostics(identity)

    @app.post('/api/planning-jobs/{identity}/cancel')
    async def cancel_planning(identity: str):
        return planning_service.cancel(identity)

    @app.get('/api/planning-candidates/{identity}')
    def get_planning_candidate(identity: str):
        return db.plans.candidate(identity)

    @app.post('/api/planning-candidates/{identity}/apply')
    def apply_planning_candidate(identity: str, payload: PlanVersionInput):
        return db.plans.apply(identity, payload.expected_version)

    @app.post('/api/generation-preview')
    def preview_generation(payload: GenerationInput):
        work = db.get_work(payload.work_id)
        return db.generation_preview(payload.work_id, payload.operation, payload.chapter_id, payload.instruction, writing_pack(work['genre']))

    @app.post('/api/generations')
    async def generate(payload: GenerationInput):
        settings = db.settings(public=False)
        require_settings(settings)
        work = db.get_work(payload.work_id)
        job = db.begin_job(payload.work_id, payload.operation, payload.chapter_id, payload.instruction, writing_pack(work['genre']), payload.context_token)
        service.start(job, settings)
        return job

    @app.get('/api/works/{identity}/memory')
    def memory_state(identity: str):
        return db.memories.state(identity)

    @app.get('/api/works/{identity}/memory/sources/{revision_id}')
    def memory_source(identity: str, revision_id: str):
        return db.memories.source(identity, revision_id)

    @app.put('/api/chapters/{identity}/memory')
    def save_memory(identity: str, payload: MemorySaveInput):
        return db.memories.save(identity, payload.document.model_dump(), payload.expected_version,
                                payload.source_revision_id, payload.expected_basis_hash, payload.job_id)

    @app.post('/api/memory-jobs')
    async def start_memory(payload: MemoryJobInput):
        settings = db.settings(public=False)
        require_settings(settings)
        task = db.memories.begin_job(payload.chapter_id, payload.expected_version,
                                     payload.expected_revision_id, payload.expected_basis_hash)
        memory_service.start(task, settings)
        return task

    @app.get('/api/memory-jobs/{identity}')
    def memory_job(identity: str):
        return db.memories.job(identity)

    @app.post('/api/memory-jobs/{identity}/cancel')
    async def cancel_memory(identity: str):
        return memory_service.cancel(identity)

    @app.post('/api/memory-jobs/{identity}/dismiss')
    def dismiss_memory(identity: str):
        return db.memories.dismiss(identity)

    @app.get('/api/jobs/{identity}')
    def get_job(identity: str):
        return db.job(identity)

    @app.post('/api/rewrites')
    async def start_rewrite(payload: RewriteInput):
        settings = db.settings(public=False)
        require_settings(settings)
        task = db.rewrites.begin(payload.chapter_id, payload.expected_version, payload.start,
                                 payload.end, payload.selected_text, payload.instruction)
        rewrite_service.start(task, settings)
        return task

    @app.get('/api/rewrites/{identity}')
    def rewrite_job(identity: str):
        return db.rewrites.job(identity)

    @app.get('/api/chapters/{identity}/rewrite')
    def latest_rewrite(identity: str):
        return db.rewrites.latest(identity)

    @app.post('/api/rewrites/{identity}/cancel')
    async def cancel_rewrite(identity: str):
        return rewrite_service.cancel(identity)

    @app.post('/api/rewrites/{identity}/apply')
    def apply_rewrite(identity: str, payload: RewriteApplyInput):
        return db.rewrites.apply(identity, payload.expected_version, payload.replacement)

    @app.post('/api/reviews')
    async def start_review(payload: ReviewInput):
        settings = db.settings(public=False)
        require_settings(settings)
        task = db.reviews.begin(payload.chapter_id, payload.expected_version, payload.instruction)
        review_service.start(task, settings)
        return task

    @app.get('/api/reviews/{identity}')
    def review_job(identity: str):
        return db.reviews.job(identity)

    @app.get('/api/chapters/{identity}/review')
    def latest_review(identity: str):
        return db.reviews.latest(identity)

    @app.post('/api/reviews/{identity}/cancel')
    async def cancel_review(identity: str):
        return review_service.cancel(identity)

    @app.patch('/api/reviews/{identity}/issues/{issue_id}')
    def review_decision(identity: str, issue_id: str, payload: ReviewDecisionInput):
        return db.reviews.decide(identity, issue_id, payload.expected_version, payload.status, payload.note)

    @app.post('/api/jobs/{identity}/cancel')
    async def cancel(identity: str):
        return service.cancel(identity)

    @app.get('/api/candidates/{identity}')
    def get_candidate(identity: str):
        return db.candidate(identity)

    @app.post('/api/candidates/{identity}/apply')
    def apply(identity: str, payload: VersionInput):
        return db.apply_candidate(identity, payload.expected_version)

    @app.patch('/api/chapters/{identity}')
    def save(identity: str, payload: ChapterInput):
        return db.save_chapter(identity, payload.content, payload.expected_version, payload.title)

    @app.get('/api/chapters/{identity}/revisions')
    def revisions(identity: str):
        return {'revisions': db.revisions(identity)}

    @app.post('/api/chapters/{identity}/restore')
    def restore(identity: str, payload: RestoreInput):
        return db.restore(identity, payload.revision_id, payload.expected_version)

    @app.post('/api/chapters/{identity}/confirm')
    def confirm(identity: str, payload: VersionInput):
        return db.confirm(identity, payload.expected_version)

    @app.get('/api/works/{identity}/export')
    def export(identity: str):
        work = db.get_work(identity)
        lines = [work['title'], '当前已保存稿导出（包含待审稿）', '示例，不调用 AI' if work['source'] == 'demo' else '', '']
        for chapter in work['chapters']:
            lines.extend([chapter['title'], chapter['content'], ''])
        filename = quote(work['title'][:80], safe='') + '.txt'
        return Response('\n\n'.join(lines), media_type='text/plain; charset=utf-8', headers={'Content-Disposition': f"attachment; filename=novel.txt; filename*=UTF-8''{filename}"})

    # Optional production frontend. API paths always stay outside the SPA fallback.
    static_dir = os.environ.get('FICTION_FRONTEND_DIR')
    if static_dir and Path(static_dir).is_dir():
        root = Path(static_dir).resolve()

        @app.get('/{path:path}', include_in_schema=False)
        def frontend(path: str):
            if path == 'api' or path.startswith('api/'):
                return JSONResponse({'code': 'NOT_FOUND', 'message': '接口不存在。'}, status_code=404)
            target = (root / path).resolve()
            if target.is_relative_to(root) and target.is_file():
                return FileResponse(target)
            return FileResponse(root / 'index.html')

    return app


app = create_app()
