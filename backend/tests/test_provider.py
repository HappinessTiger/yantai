import asyncio
import json

import httpx
import pytest

from app.provider import OpenAIProvider, ProviderError


SETTINGS = {'base_url': 'https://provider.invalid/v1', 'model': 'fake', 'api_key': 'secret-never-echo'}


def run_response(response, base_url=None):
    requests = []
    def handle(request):
        requests.append(request)
        return response
    provider = OpenAIProvider({**SETTINGS, **({'base_url': base_url} if base_url else {})}, httpx.MockTransport(handle))
    seen = []
    async def collect(text):
        seen.append(text)
    value = asyncio.run(provider.generate([{'role': 'user', 'content': '测试'}], collect))
    return value, seen, requests


def sse(finish=None, done=True):
    content = 'data: ' + json.dumps({'choices': [{'delta': {'content': '测试正文'}, 'finish_reason': None}]}, ensure_ascii=False) + '\n\n'
    if finish:
        content += 'data: ' + json.dumps({'choices': [{'delta': {}, 'finish_reason': finish}]}) + '\n\n'
    if done:
        content += 'data: [DONE]\n\n'
    return httpx.Response(200, text=content, headers={'content-type': 'text/event-stream'})


def test_valid_sse_completion_and_full_endpoint():
    text, seen, requests = run_response(sse('stop'), 'https://provider.invalid/v1/chat/completions')
    assert text == '测试正文' and seen[-1] == text
    assert str(requests[0].url) == 'https://provider.invalid/v1/chat/completions'


@pytest.mark.parametrize('reason', [None, 'length', 'tool_calls', 'content_filter'])
def test_done_without_normal_finish_never_yields_complete_candidate(reason):
    with pytest.raises(ProviderError):
        run_response(sse(reason))


def test_abrupt_stream_end_without_completion_fails():
    with pytest.raises(ProviderError):
        run_response(sse(done=False))


def test_supplier_error_body_and_credentials_are_not_exposed():
    with pytest.raises(ProviderError) as failure:
        run_response(httpx.Response(401, text='Authorization: secret-never-echo internal body'))
    assert 'secret-never-echo' not in str(failure.value)
    assert 'internal body' not in str(failure.value)


def test_json_response_also_requires_explicit_complete_signal():
    response = httpx.Response(200, json={'choices': [{'message': {'content': '非流式正文'}, 'finish_reason': 'stop'}]})
    text, _, _ = run_response(response)
    assert text == '非流式正文'
    with pytest.raises(ProviderError):
        run_response(httpx.Response(200, json={'choices': [{'message': {'content': '半章'}}]}))
