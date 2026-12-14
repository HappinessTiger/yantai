"""One bounded Images API request; no automatic retry or remote result-URL fetch."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json

import httpx

from .database import DomainError


MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


class ImageProviderError(Exception):
    def __init__(self, message):
        self.message = message
        super().__init__(message)


def require_image_settings(settings):
    if not all(settings.get(key) for key in ('base_url', 'model', 'api_key')):
        raise DomainError('IMAGE_MODEL_NOT_CONFIGURED', '请先在作品封面中配置图片 API 地址、图片模型名和密钥。', 409)


class ImageProvider:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.transport = transport

    async def generate(self, prompt):
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000:
            raise ImageProviderError('封面描述与故事纲要合计过长，请缩短补充要求后重试；本次未请求图片模型。')
        base = self.settings['base_url'].rstrip('/')
        if base.endswith('/chat/completions') or base.endswith('/responses'):
            raise ImageProviderError('这里需要图片 API 地址，请填写服务基础地址或以 /images/generations 结尾的地址。')
        endpoint = base if base.endswith('/images/generations') else base + '/images/generations'
        # GPT image models return base64 by default; response_format is unsupported.
        payload = {'model': self.settings['model'], 'prompt': prompt, 'n': 1, 'size': '1024x1536'}
        headers = {'Authorization': 'Bearer ' + self.settings['api_key'], 'Accept': 'application/json'}
        try:
            async with asyncio.timeout(300):
                async with httpx.AsyncClient(timeout=httpx.Timeout(290, connect=15), follow_redirects=False, transport=self.transport) as client:
                    async with client.stream('POST', endpoint, json=payload, headers=headers) as response:
                        if response.status_code >= 300:
                            code = response.status_code
                            if code in (401, 403):
                                raise ImageProviderError('图片服务拒绝认证，请检查图片模型密钥和权限。')
                            if code == 429:
                                raise ImageProviderError('图片服务请求受限，请稍后手动重试。')
                            raise ImageProviderError(f'图片服务返回 HTTP {code}，请检查图片 API 地址、模型和竖版尺寸支持。')
                        chunks = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(chunks) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise ImageProviderError('图片服务响应超过本地限制，未保存候选；请使用返回较小图片的模型。')
                            chunks.extend(chunk)
                        data = json.loads(chunks)
            items = data.get('data') if isinstance(data, dict) else None
            if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
                raise ImageProviderError('图片服务没有返回一张完整图片，当前封面保持不变。')
            encoded = items[0].get('b64_json')
            if not isinstance(encoded, str) or not encoded:
                if items[0].get('url'):
                    raise ImageProviderError('该图片接口只返回了图片网址；当前接入需要 data[0].b64_json 图片数据，请使用支持该格式的接口。')
                raise ImageProviderError('图片接口缺少 b64_json 图片数据，未保存候选。')
            if len(encoded) > ((MAX_IMAGE_BYTES + 2) // 3) * 4:
                raise ImageProviderError('图片超过 10 MiB，未保存候选；请使用返回较小图片的模型。')
            raw = base64.b64decode(encoded, validate=True)
            if not raw or len(raw) > MAX_IMAGE_BYTES:
                raise ImageProviderError('图片为空或超过 10 MiB，未保存候选。')
            return raw
        except asyncio.CancelledError:
            raise
        except ImageProviderError:
            raise
        except (httpx.TimeoutException, TimeoutError):
            raise ImageProviderError('图片生成超时，当前封面保持不变；不会自动重试。') from None
        except httpx.HTTPError:
            raise ImageProviderError('无法连接图片服务，请检查网络与图片 API 地址。') from None
        except (ValueError, KeyError, TypeError, binascii.Error):
            raise ImageProviderError('图片服务返回格式无法识别，当前封面保持不变。') from None
