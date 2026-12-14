"""兼容 chat/completions 的受控适配器；永不回显供应商错误正文或请求头。"""
from __future__ import annotations

import asyncio
import json
from urllib.parse import urlsplit
import httpx

from .database import DomainError


class ProviderError(Exception):
    def __init__(self, message):
        self.message = message
        super().__init__(message)


def validate_base_url(value: str) -> str:
    value = value.strip().rstrip('/')
    if not value:
        return value
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or any(c.isspace() for c in value):
            raise ValueError()
        _ = parsed.port
    except ValueError:
        raise DomainError('INVALID_MODEL_URL', '请输入 http 或 https 模型 API 地址，不包含账号、密码、查询参数或片段。', 422)
    return value


def require_settings(settings):
    if not settings.get('base_url') or not settings.get('model') or not settings.get('api_key'):
        raise DomainError('MODEL_NOT_CONFIGURED', '请先在模型设置中填写 API 地址、模型名和密钥；示例作品无需模型。', 409)


class OpenAIProvider:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.transport = transport

    async def generate(self, messages, on_text, max_tokens=6000):
        base = self.settings['base_url'].rstrip('/')
        endpoint = base if base.endswith('/chat/completions') else base + '/chat/completions'
        payload = {'model': self.settings['model'], 'messages': messages, 'stream': True, 'max_tokens': max_tokens}
        headers = {'Authorization': 'Bearer ' + self.settings['api_key'], 'Accept': 'text/event-stream'}
        text, finish = '', None
        try:
            async with asyncio.timeout(300):
                async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=15), follow_redirects=False, transport=self.transport) as client:
                    async with client.stream('POST', endpoint, json=payload, headers=headers) as response:
                        if response.status_code >= 300:
                            code = response.status_code
                            if code in (401, 403):
                                raise ProviderError('模型服务拒绝认证，请检查密钥和模型权限。')
                            if code == 429:
                                raise ProviderError('模型服务请求受限，请稍后手动重试。')
                            raise ProviderError(f'模型服务返回 HTTP {code}，请检查 API 地址和模型配置。')
                        # Some compatible endpoints ignore stream; require their explicit stop signal too.
                        if 'application/json' in response.headers.get('content-type', ''):
                            raw = await response.aread()
                            if len(raw) > 1_000_000:
                                raise ProviderError('模型响应超过本地限制，请缩短目标章长。')
                            data = json.loads(raw)
                            choice = data['choices'][0]
                            text = choice['message'].get('content') or ''
                            finish = choice.get('finish_reason')
                            if not isinstance(text, str):
                                raise ProviderError('模型返回了不支持的正文格式。')
                            await on_text(text)
                        else:
                            async for line in response.aiter_lines():
                                if not line.startswith('data:'):
                                    continue
                                raw = line[5:].strip()
                                if raw == '[DONE]':
                                    break
                                if not raw:
                                    continue
                                data = json.loads(raw)
                                if 'error' in data:
                                    raise ProviderError('模型服务在生成过程中返回错误，部分文本仅供查看。')
                                choices = data.get('choices', [])
                                if not choices:
                                    continue
                                choice = next((item for item in choices if item.get('index', 0) == 0), choices[0])
                                content = choice.get('delta', {}).get('content')
                                if content:
                                    if not isinstance(content, str):
                                        raise ProviderError('模型返回了不支持的正文格式。')
                                    text += content
                                    if len(text) > 100_000:
                                        raise ProviderError('正文超过本地限制，部分文本仅供查看。')
                                    await on_text(text)
                                if choice.get('finish_reason') is not None:
                                    finish = choice['finish_reason']
            if finish == 'length':
                raise ProviderError('模型输出因长度限制被截断，部分文本未作为完整章节保存；请缩短目标章长后重试。')
            if finish != 'stop':
                raise ProviderError('未收到模型正常完成信号，部分文本未作为完整候选保存。')
            if not text.strip():
                raise ProviderError('模型返回空正文，请检查模型或修改要求后重试。')
            return text
        except asyncio.CancelledError:
            raise
        except ProviderError:
            raise
        except (httpx.TimeoutException, TimeoutError):
            raise ProviderError('模型响应超时，已收到的部分文本保留供查看；不会自动重试。') from None
        except httpx.HTTPError:
            raise ProviderError('无法连接模型服务，请检查网络和 API 地址。') from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError('模型响应格式无法识别，未保存为完整候选。') from None

    async def test(self):
        async def ignore(_text):
            pass
        await self.generate([{'role': 'user', 'content': '请只回复 OK。'}], ignore, max_tokens=512)
