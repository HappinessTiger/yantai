"""Images API adapter checks with MockTransport only; no external HTTP requests."""
import asyncio
import base64
import json

import httpx
import pytest

from app.image_provider import ImageProvider, ImageProviderError, MAX_IMAGE_BYTES, MAX_RESPONSE_BYTES


SETTINGS = {'base_url': 'https://images.invalid/v1', 'model': 'fake-image', 'api_key': 'image-secret-never-echo'}


def provider_for(response, base_url=None):
    requests = []

    def handler(request):
        requests.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    provider = ImageProvider({**SETTINGS, **({'base_url': base_url} if base_url else {})}, transport=httpx.MockTransport(handler))
    return provider, requests


def successful(raw=b'test-image-bytes'):
    return httpx.Response(200, json={'data': [{'b64_json': base64.b64encode(raw).decode('ascii')}]})


@pytest.mark.parametrize('base', ['https://images.invalid/v1', 'https://images.invalid/v1/images/generations/'])
def test_images_payload_is_single_portrait_without_unsupported_response_format(base):
    provider, requests = provider_for(successful(), base)
    raw = asyncio.run(provider.generate('水墨武侠封面'))
    assert raw == b'test-image-bytes' and len(requests) == 1
    request = requests[0]
    assert str(request.url) == 'https://images.invalid/v1/images/generations'
    assert request.method == 'POST' and request.headers['Authorization'] == 'Bearer image-secret-never-echo'
    assert json.loads(request.content) == {'model': 'fake-image', 'prompt': '水墨武侠封面', 'n': 1, 'size': '1024x1536'}
    assert 'response_format' not in json.loads(request.content)


def test_url_only_result_is_rejected_without_fetching_remote_url_or_forwarding_key():
    remote = 'https://other-host.invalid/PRIVATE_IMAGE_URL'
    provider, requests = provider_for(httpx.Response(200, json={'data': [{'url': remote}]}))
    with pytest.raises(ImageProviderError) as caught:
        asyncio.run(provider.generate('封面'))
    assert len(requests) == 1 and requests[0].url.host == 'images.invalid'
    assert remote not in str(caught.value) and SETTINGS['api_key'] not in str(caught.value)


def test_redirect_is_not_followed_and_does_not_forward_credentials():
    provider, requests = provider_for(httpx.Response(307, headers={'location': 'https://other-host.invalid/PRIVATE_REDIRECT'}, text='PRIVATE_REDIRECT_BODY'))
    with pytest.raises(ImageProviderError) as caught:
        asyncio.run(provider.generate('封面'))
    assert len(requests) == 1 and requests[0].url.host == 'images.invalid'
    assert 'PRIVATE_' not in str(caught.value) and SETTINGS['api_key'] not in str(caught.value)


@pytest.mark.parametrize('status', [401, 403, 429, 500])
def test_http_failure_is_safe_and_never_retried(status):
    provider, requests = provider_for(httpx.Response(status, text='PRIVATE_SUPPLIER_BODY image-secret-never-echo'))
    with pytest.raises(ImageProviderError) as caught:
        asyncio.run(provider.generate('封面'))
    assert len(requests) == 1
    assert 'PRIVATE_SUPPLIER_BODY' not in str(caught.value) and SETTINGS['api_key'] not in str(caught.value)


@pytest.mark.parametrize('body', [
    b'PRIVATE_INVALID_JSON',
    b'{"data":[]}',
    b'{"data":[{},{}]}',
    b'{"data":[{"b64_json":""}]}',
    b'{"data":[{"b64_json":"PRIVATE_NOT_BASE64%%%"}]}',
    b'{"data":[{"b64_json":null}]}',
])
def test_malformed_empty_or_invalid_base64_response_fails_without_echoing_body(body):
    provider, requests = provider_for(httpx.Response(200, content=body))
    with pytest.raises(ImageProviderError) as caught:
        asyncio.run(provider.generate('封面'))
    assert len(requests) == 1 and 'PRIVATE_' not in str(caught.value)


@pytest.mark.parametrize('boundary', ['response', 'decoded_image'])
def test_response_and_decoded_image_size_limits(boundary):
    response = httpx.Response(200, content=b'x' * (MAX_RESPONSE_BYTES + 1)) if boundary == 'response' else successful(b'x' * (MAX_IMAGE_BYTES + 1))
    provider, requests = provider_for(response)
    with pytest.raises(ImageProviderError):
        asyncio.run(provider.generate('封面'))
    assert len(requests) == 1


@pytest.mark.parametrize('error', [httpx.ReadTimeout('PRIVATE_TIMEOUT image-secret-never-echo'), httpx.ConnectError('PRIVATE_NETWORK image-secret-never-echo')])
def test_timeout_or_network_error_is_safe_and_not_retried(error):
    provider, requests = provider_for(error)
    with pytest.raises(ImageProviderError) as caught:
        asyncio.run(provider.generate('封面'))
    assert len(requests) == 1
    assert 'PRIVATE_' not in str(caught.value) and SETTINGS['api_key'] not in str(caught.value)


@pytest.mark.parametrize('prompt', ['', '   ', '字' * 32001])
def test_invalid_prompt_never_sends_request(prompt):
    provider, requests = provider_for(successful())
    with pytest.raises(ImageProviderError):
        asyncio.run(provider.generate(prompt))
    assert requests == []


@pytest.mark.parametrize('endpoint', ['https://images.invalid/v1/chat/completions', 'https://images.invalid/v1/responses'])
def test_text_endpoint_is_rejected_before_http_request(endpoint):
    provider, requests = provider_for(successful(), endpoint)
    with pytest.raises(ImageProviderError):
        asyncio.run(provider.generate('封面'))
    assert requests == []
