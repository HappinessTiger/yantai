"""Independent, versioned cover assets; an AI image remains a candidate until adopted."""
from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
from urllib.parse import urlsplit
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from .database import DomainError, idea_hash, now, uid
from .provider import validate_base_url


COVER_SCHEMA = """
CREATE TABLE IF NOT EXISTS cover_assets (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), content BLOB NOT NULL,
 width INTEGER NOT NULL, height INTEGER NOT NULL, source TEXT NOT NULL CHECK(source IN ('upload','ai')),
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_covers (
 work_id TEXT PRIMARY KEY REFERENCES works(id), version INTEGER NOT NULL,
 asset_id TEXT REFERENCES cover_assets(id)
);
CREATE TABLE IF NOT EXISTS cover_jobs (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES works(id), status TEXT NOT NULL,
 message TEXT NOT NULL, error TEXT, base_version INTEGER NOT NULL, input_json TEXT NOT NULL,
 candidate_asset_id TEXT REFERENCES cover_assets(id), applied INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_cover_job ON cover_jobs(work_id) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS cover_jobs_work ON cover_jobs(work_id,created_at);
"""


def normalize_image(raw):
    """Decode trusted formats, orient, flatten and re-encode without source metadata."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise DomainError('INVALID_COVER_IMAGE', '请提供完整的 PNG、JPEG 或 WebP 静态图片。', 422)
    if len(raw) > 10 * 1024 * 1024:
        raise DomainError('COVER_IMAGE_TOO_LARGE', '封面图片不得超过 10 MiB，请压缩后重试。', 422)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as source:
                if source.format not in ('PNG', 'JPEG', 'WEBP'):
                    raise DomainError('INVALID_COVER_FORMAT', '封面只支持 PNG、JPEG 或 WebP 静态图片。', 422)
                width, height = source.size
                if not (64 <= width <= 8192 and 64 <= height <= 8192) or width * height > 20_000_000:
                    raise DomainError('INVALID_COVER_DIMENSIONS', '图片每边须为 64–8192 像素，且总像素不超过 2000 万。', 422)
                if getattr(source, 'is_animated', False) or getattr(source, 'n_frames', 1) != 1:
                    raise DomainError('ANIMATED_COVER_NOT_SUPPORTED', '封面仅支持单帧静态图片，请先导出静态 PNG、JPEG 或 WebP。', 422)
                source.verify()
            with Image.open(BytesIO(raw)) as source:
                source.load()
                oriented = ImageOps.exif_transpose(source)
                rgba = oriented.convert('RGBA')
                image = Image.new('RGB', rgba.size, 'white')
                image.paste(rgba, mask=rgba.getchannel('A'))
                width, height = image.size
                scale = min(1.0, 1800 / max(width, height), 1200 / width)
                if scale < 1:
                    image = image.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.Resampling.LANCZOS)
                output = BytesIO()
                # A new RGB image has no original EXIF, comments or embedded profile.
                image.save(output, format='JPEG', quality=88, optimize=True)
                result = output.getvalue()
                if len(result) > 5 * 1024 * 1024:
                    raise DomainError('COVER_OUTPUT_TOO_LARGE', '封面转换后仍超过 5 MiB，请简化或压缩原图后重试。', 422)
                return result, image.width, image.height
    except DomainError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise DomainError('INVALID_COVER_IMAGE', '图片无法完整解码或超出安全尺寸，请重新导出 PNG、JPEG 或 WebP 静态图片。', 422) from None


def _version(value):
    if type(value) is not int or value < 0:
        raise DomainError('INVALID_INPUT', '请提供有效的封面版本号。', 422)


def _origin(value):
    parsed = urlsplit(value)
    return parsed.scheme.lower(), (parsed.hostname or '').lower(), parsed.port or (443 if parsed.scheme == 'https' else 80)


class CoverStorage:
    def __init__(self, db):
        self.db = db
        self.settings_path = db.directory / 'cover-settings.json'
        self.settings_lock = threading.Lock()

    @staticmethod
    def _asset_dict(row):
        if row is None:
            return None
        return {key: row[key] for key in ('id', 'width', 'height', 'source', 'created_at')} | {'url': f'/api/cover-assets/{row["id"]}'}

    def describe(self, conn, work_id):
        pointer = conn.execute('SELECT version,asset_id FROM work_covers WHERE work_id=?', (work_id,)).fetchone()
        asset = conn.execute('SELECT id,width,height,source,created_at FROM cover_assets WHERE id=? AND work_id=?', (pointer['asset_id'], work_id)).fetchone() if pointer and pointer['asset_id'] else None
        return {'cover_version': pointer['version'] if pointer else 0, 'cover': self._asset_dict(asset)}

    def _sources_current(self, conn, row):
        work = self.db.required(conn, 'works', row['work_id'])
        inputs = json.loads(row['input_json'])
        return (self.describe(conn, row['work_id'])['cover_version'] == row['base_version']
                and work['title'] == inputs['title'] and work['genre'] == inputs['genre']
                and idea_hash(work['idea']) == inputs['source_idea_hash'])

    def _public(self, conn, row):
        inputs = json.loads(row['input_json'])
        asset = conn.execute('SELECT id,width,height,source,created_at FROM cover_assets WHERE id=? AND work_id=?', (row['candidate_asset_id'], row['work_id'])).fetchone() if row['candidate_asset_id'] else None
        return {key: row[key] for key in ('id', 'work_id', 'status', 'message', 'error', 'base_version')} | {
            'instruction': inputs.get('instruction', ''), 'asset': self._asset_dict(asset), 'applied': bool(row['applied']),
            'can_apply': bool(row['status'] == 'completed' and not row['applied'] and asset and self._sources_current(conn, row)),
        }

    def state(self, work_id, conn=None):
        if conn is None:
            with self.db.connection() as connection:
                return self.state(work_id, connection)
        self.db.required(conn, 'works', work_id)
        cover = self.describe(conn, work_id)
        job = conn.execute('SELECT * FROM cover_jobs WHERE work_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1', (work_id,)).fetchone()
        return {'work_id': work_id, 'version': cover['cover_version'], 'cover': cover['cover'], 'job': self._public(conn, job) if job else None}

    def asset(self, identity):
        with self.db.connection() as conn:
            return self.db.required(conn, 'cover_assets', identity)

    def _check_version(self, conn, work_id, expected_version):
        self.db.required(conn, 'works', work_id)
        if self.describe(conn, work_id)['cover_version'] != expected_version:
            raise DomainError('VERSION_CONFLICT', '封面已有更新，请刷新后比较；现有封面未被覆盖。', 409)

    def _point(self, conn, work_id, asset_id, expected_version):
        self._check_version(conn, work_id, expected_version)
        conn.execute('INSERT INTO work_covers(work_id,version,asset_id) VALUES(?,?,?) ON CONFLICT(work_id) DO UPDATE SET version=excluded.version,asset_id=excluded.asset_id', (work_id, expected_version + 1, asset_id))
        conn.execute('UPDATE works SET updated_at=? WHERE id=?', (now(), work_id))

    @staticmethod
    def _insert_asset(conn, work_id, normalized, source):
        content, width, height = normalized
        identity = uid()
        conn.execute('INSERT INTO cover_assets(id,work_id,content,width,height,source,created_at) VALUES(?,?,?,?,?,?,?)', (identity, work_id, content, width, height, source, now()))
        return identity

    def upload(self, work_id, expected_version, rawbytes):
        _version(expected_version)
        normalized = normalize_image(rawbytes)
        with self.db.connection(write=True) as conn:
            self._check_version(conn, work_id, expected_version)
            identity = self._insert_asset(conn, work_id, normalized, 'upload')
            self._point(conn, work_id, identity, expected_version)
            return self.state(work_id, conn)

    def remove(self, work_id, expected_version):
        _version(expected_version)
        with self.db.connection(write=True) as conn:
            self._point(conn, work_id, None, expected_version)
            return self.state(work_id, conn)

    def begin(self, work_id, expected_version, instruction):
        _version(expected_version)
        if not isinstance(instruction, str) or len(instruction) > 3000:
            raise DomainError('INVALID_INSTRUCTION', '封面设计要求不能超过 3000 字符。', 422)
        with self.db.connection(write=True) as conn:
            self._check_version(conn, work_id, expected_version)
            # Cover generation is deliberately independent of prose/planning jobs.
            if conn.execute("SELECT 1 FROM cover_jobs WHERE work_id=? AND status IN ('queued','running')", (work_id,)).fetchone():
                raise DomainError('COVER_JOB_ACTIVE', '本作品已有封面任务进行中，请等待完成或先取消。', 409)
            work = self.db.required(conn, 'works', work_id)
            inputs = {'work_id': work_id, 'title': work['title'], 'genre': work['genre'], 'idea': work['idea'],
                      'source_idea_hash': idea_hash(work['idea']), 'instruction': instruction}
            identity, stamp = uid(), now()
            conn.execute('INSERT INTO cover_jobs(id,work_id,status,message,base_version,input_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                         (identity, work_id, 'queued', '封面生成任务已排队。', expected_version, json.dumps(inputs, ensure_ascii=False), stamp, stamp))
            conn.execute("UPDATE works SET source='ai',updated_at=? WHERE id=?", (stamp, work_id))
            return self._public(conn, self.db.required(conn, 'cover_jobs', identity))

    def job(self, identity, public=True):
        with self.db.connection() as conn:
            row = self.db.required(conn, 'cover_jobs', identity)
            return self._public(conn, row) if public else row

    def progress(self, identity, message):
        with self.db.connection(write=True) as conn:
            changed = conn.execute("UPDATE cover_jobs SET status='running',message=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (message, now(), identity))
            return changed.rowcount == 1

    def terminate(self, identity, status, message):
        if status not in ('cancelled', 'interrupted', 'failed'):
            raise ValueError('Unsupported cover terminal state')
        with self.db.connection(write=True) as conn:
            conn.execute("UPDATE cover_jobs SET status=?,message=?,error=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (status, message, message if status != 'cancelled' else None, now(), identity))
            return self._public(conn, self.db.required(conn, 'cover_jobs', identity))

    def finish(self, identity, rawbytes):
        with self.db.connection() as conn:
            job = self.db.required(conn, 'cover_jobs', identity)
            if job['status'] not in ('queued', 'running'):
                return False
        normalized = normalize_image(rawbytes)
        with self.db.connection(write=True) as conn:
            job = self.db.required(conn, 'cover_jobs', identity)
            if job['status'] not in ('queued', 'running'):
                return False
            asset_id = self._insert_asset(conn, job['work_id'], normalized, 'ai')
            message = '封面候选已生成，请核对构图及图中文字后采用。' if self._sources_current(conn, job) else '封面候选已生成，但封面或作品资料已变化；仅供查看，请根据最新资料重新生成。'
            conn.execute("UPDATE cover_jobs SET status='completed',message=?,candidate_asset_id=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (message, asset_id, now(), identity))
            return True

    def apply(self, identity, expected_version):
        _version(expected_version)
        with self.db.connection(write=True) as conn:
            job = self.db.required(conn, 'cover_jobs', identity)
            if job['status'] != 'completed' or not job['candidate_asset_id']:
                raise DomainError('CANDIDATE_UNAVAILABLE', '封面任务尚未完整完成，不能采用。', 409)
            if job['applied']:
                raise DomainError('COVER_ALREADY_APPLIED', '这份封面已经采用，不能重复采用。', 409)
            if expected_version != job['base_version']:
                raise DomainError('VERSION_CONFLICT', '候选依据的封面版本不同，请刷新后比较。', 409)
            self._check_version(conn, job['work_id'], expected_version)
            if not self._sources_current(conn, job):
                raise DomainError('CONTEXT_CHANGED', '作品书名、题材或总纲已变化，请根据最新资料重新生成封面。', 409)
            asset = self.db.required(conn, 'cover_assets', job['candidate_asset_id'])
            if asset['work_id'] != job['work_id']:
                raise DomainError('CANDIDATE_UNAVAILABLE', '封面候选不属于当前作品，不能采用。', 409)
            self._point(conn, job['work_id'], asset['id'], expected_version)
            conn.execute('UPDATE cover_jobs SET applied=1,updated_at=? WHERE id=?', (now(), identity))
            return self.state(job['work_id'], conn)

    def settings(self, public=True):
        value = {'base_url': '', 'model': '', 'api_key': ''}
        if self.settings_path.exists():
            try:
                stored = json.loads(self.settings_path.read_text(encoding='utf-8'))
                if not isinstance(stored, dict) or any(not isinstance(stored.get(key, ''), str) for key in value):
                    raise ValueError('Invalid cover settings')
                value.update({key: stored.get(key, '') for key in value})
            except (OSError, ValueError, TypeError):
                raise DomainError('COVER_SETTINGS_UNREADABLE', '封面模型配置无法读取，请检查本地数据目录。', 500) from None
        return {'base_url': value['base_url'], 'model': value['model'], 'has_api_key': bool(value['api_key'])} if public else value

    def save_settings(self, fields):
        if not isinstance(fields, dict) or set(fields) - {'base_url', 'model', 'api_key'}:
            raise DomainError('INVALID_COVER_SETTINGS', '封面模型配置字段无效。', 422)
        for key, maximum in (('base_url', 2000), ('model', 200), ('api_key', 4000)):
            value = fields.get(key)
            if value is None and key == 'api_key':
                continue
            if key in fields and (not isinstance(value, str) or len(value) > maximum or '\r' in value or '\n' in value):
                raise DomainError('INVALID_COVER_SETTINGS', '封面模型配置格式无效，字段不能包含换行。', 422)
        with self.settings_lock:
            value = self.settings(public=False)
            new_base = validate_base_url(fields.get('base_url', value['base_url']))
            if value['api_key'] and fields.get('api_key') is None and _origin(new_base) != _origin(value['base_url']):
                raise DomainError('COVER_KEY_ORIGIN_CHANGED', '模型 API 地址的服务来源已变化，请重新填写密钥，或清空密钥后保存，避免把已有密钥发往其他服务。', 409)
            value['base_url'] = new_base
            if 'model' in fields:
                value['model'] = fields['model'].strip()
            if fields.get('api_key') is not None:
                value['api_key'] = fields['api_key'].strip()
            temporary = None
            try:
                descriptor, temporary = tempfile.mkstemp(prefix='cover-settings-', suffix='.tmp', dir=self.db.directory)
                with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
                    json.dump(value, handle, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.settings_path)
                temporary = None
            except OSError:
                raise DomainError('COVER_SETTINGS_SAVE_FAILED', '封面模型配置保存失败，请检查数据目录权限。', 500) from None
            finally:
                if temporary:
                    Path(temporary).unlink(missing_ok=True)
            return self.settings()
