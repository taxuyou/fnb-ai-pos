"""OpenAI-compatible live LLM gateway tests using httpx.MockTransport (no network)."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from app.config import Settings
from app.services.llm import (
    LLMGatewayError,
    MockLLMGateway,
    OpenAICompatGateway,
    build_llm_gateway,
)

BASE_URL = "http://test/v1"
FAKE_BEARER = "placeholder-bearer-value"


def _ok_body(content: str = '{"intent": "TREND", "params": {}}') -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


async def _call(gateway: OpenAICompatGateway) -> str:
    return await gateway.complete(
        purpose="intent_classification",
        system_prompt="SYS",
        user_prompt="질의: 요즘 손님 반응 어때?",
    )


def test_gateway_model_attribute():
    assert MockLLMGateway().model == "mock"
    gw = OpenAICompatGateway(api_key=FAKE_BEARER, base_url=BASE_URL, model="test-model")
    assert gw.model == "test-model"


async def test_empty_api_key_rejected_by_default_and_logs_warning(caplog):
    settings = Settings(llm_mode="live", openai_api_key="", llm_allow_empty_api_key=False)
    with caplog.at_level(logging.WARNING):
        gw = build_llm_gateway(settings)
    try:
        assert isinstance(gw, OpenAICompatGateway)
        assert gw.enabled is False
        assert any("LLM_MODE=live" in record.message for record in caplog.records)
        with pytest.raises(LLMGatewayError):
            await _call(gw)
    finally:
        await gw.close()


async def test_allow_empty_api_key_enables_gateway_without_auth_header():
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        return httpx.Response(200, json=_ok_body())

    gw = OpenAICompatGateway(
        api_key="",
        base_url=BASE_URL,
        model="local-model",
        allow_empty_api_key=True,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert gw.enabled is True
        result = await _call(gw)
        assert result == '{"intent": "TREND", "params": {}}'
        assert len(seen_headers) == 1
        assert "authorization" not in {k.lower() for k in seen_headers[0]}
    finally:
        await gw.close()


async def test_request_payload_and_authorization_header():
    captured: list[tuple[httpx.Request, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request, json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json=_ok_body())

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="gpt-4o-mini",
        max_tokens=512,
        response_format="json_object",
        transport=httpx.MockTransport(handler),
    )
    try:
        await _call(gw)
    finally:
        await gw.close()

    assert len(captured) == 1
    req, body = captured[0]
    assert req.url.path == "/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {FAKE_BEARER}"
    assert body == {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "질의: 요즘 손님 반응 어때?"},
        ],
        "temperature": 0,
        "max_tokens": 512,
        "response_format": {"type": "json_object"},
    }


async def test_response_format_none_omits_field():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json=_ok_body())

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="local-model",
        response_format="none",
        transport=httpx.MockTransport(handler),
    )
    try:
        await _call(gw)
    finally:
        await gw.close()

    assert len(bodies) == 1
    assert "response_format" not in bodies[0]
    assert bodies[0]["max_tokens"] == 384


async def test_400_with_response_format_retries_once_without_response_format():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "unsupported response_format"}})
        return httpx.Response(200, json=_ok_body('{"intent": "ORDER", "params": {}}'))

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="local-model",
        response_format="json_object",
        transport=httpx.MockTransport(handler),
    )
    try:
        result = await _call(gw)
        assert result == '{"intent": "ORDER", "params": {}}'
        assert len(bodies) == 2
        assert "response_format" in bodies[0]
        assert "response_format" not in bodies[1]
    finally:
        await gw.close()


async def test_400_still_failing_after_fallback_does_not_backoff():
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": {"message": f"bad request {FAKE_BEARER}"}})

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="local-model",
        response_format="json_object",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(LLMGatewayError) as exc_info:
            await _call(gw)
        assert calls == 2
        assert FAKE_BEARER not in str(exc_info.value)
        assert BASE_URL not in str(exc_info.value)

        # No global circuit breaker: a second request still reaches the transport.
        with pytest.raises(LLMGatewayError):
            await _call(gw)
        assert calls == 4
    finally:
        await gw.close()


@pytest.mark.parametrize("status_code", [401, 403, 404, 422])
async def test_4xx_errors_do_not_retry_and_do_not_backoff(status_code):
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code, text=f"denied for {BASE_URL} {FAKE_BEARER}")

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="gpt-4o-mini",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(LLMGatewayError) as exc_info:
            await _call(gw)
        assert calls == 1
        assert str(status_code) in str(exc_info.value)
        assert FAKE_BEARER not in str(exc_info.value)
        assert BASE_URL not in str(exc_info.value)

        # Must not be backed off.
        with pytest.raises(LLMGatewayError):
            await _call(gw)
        assert calls == 2
    finally:
        await gw.close()


async def test_429_retries_once_and_does_not_backoff():
    responses = [
        httpx.Response(429, json={"error": "rate limit"}),
        httpx.Response(200, json=_ok_body('{"intent": "RANKING", "params": {}}')),
        httpx.Response(429, json={"error": "rate limit"}),
        httpx.Response(429, json={"error": "rate limit"}),
        httpx.Response(200, json=_ok_body('{"intent": "TREND", "params": {}}')),
    ]
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return responses.pop(0)

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="gpt-4o-mini",
        transport=httpx.MockTransport(handler),
    )
    try:
        # First 429 recovers on the single retry.
        assert await _call(gw) == '{"intent": "RANKING", "params": {}}'
        assert calls == 2

        # Persistent 429 fails after 1 retry, but does NOT trigger global backoff.
        with pytest.raises(LLMGatewayError):
            await _call(gw)
        assert calls == 4

        # Next call immediately tries the upstream again.
        assert await _call(gw) == '{"intent": "TREND", "params": {}}'
        assert calls == 5
    finally:
        await gw.close()


async def test_5xx_retries_once_then_backs_off():
    responses = [
        httpx.Response(503, text="service unavailable"),
        httpx.Response(200, json=_ok_body('{"intent": "TREND", "params": {}}')),
        httpx.Response(502, text="bad gateway"),
        httpx.Response(502, text="bad gateway"),
    ]
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return responses.pop(0)

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="gpt-4o-mini",
        failure_backoff_seconds=20.0,
        transport=httpx.MockTransport(handler),
    )
    try:
        # First 503 recovers on the single retry.
        assert await _call(gw) == '{"intent": "TREND", "params": {}}'
        assert calls == 2

        # Two consecutive 502s trip the circuit breaker.
        with pytest.raises(LLMGatewayError) as exc_info:
            await _call(gw)
        assert calls == 4
        assert "502" in str(exc_info.value)
        assert BASE_URL not in str(exc_info.value)

        # While backing off, no HTTP call is attempted.
        with pytest.raises(LLMGatewayError, match="backing off"):
            await _call(gw)
        assert calls == 4
    finally:
        await gw.close()


async def test_timeout_retries_once_then_backs_off():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout(f"timed out calling {BASE_URL}", request=request)
        if attempts == 2:
            return httpx.Response(200, json=_ok_body())
        raise httpx.ReadTimeout(f"timed out calling {BASE_URL}", request=request)

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="gpt-4o-mini",
        failure_backoff_seconds=20.0,
        transport=httpx.MockTransport(handler),
    )
    try:
        # First timeout succeeds on the single retry.
        assert await _call(gw) == '{"intent": "TREND", "params": {}}'
        assert attempts == 2

        # Two timeouts trip the circuit breaker without leaking URL.
        with pytest.raises(LLMGatewayError) as exc_info:
            await _call(gw)
        assert attempts == 4
        assert BASE_URL not in str(exc_info.value)
        assert FAKE_BEARER not in str(exc_info.value)

        with pytest.raises(LLMGatewayError, match="backing off"):
            await _call(gw)
        assert attempts == 4
    finally:
        await gw.close()


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not-json"),
        httpx.Response(200, json=["not-a-dict"]),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": ["not-a-dict"]}),
        httpx.Response(200, json={"choices": [{}]}),
        httpx.Response(200, json={"choices": [{"message": "not-a-dict"}]}),
        httpx.Response(200, json={"choices": [{"message": {}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": None}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": 42}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": ["part"]}}]}),
    ],
)
async def test_malformed_response_shapes_raise_clean_error_without_backoff(response):
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return response

    gw = OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="gpt-4o-mini",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(LLMGatewayError) as exc_info:
            await _call(gw)
        assert calls == 1
        assert BASE_URL not in str(exc_info.value)
        assert FAKE_BEARER not in str(exc_info.value)

        # Malformed body does not trip the global circuit breaker.
        with pytest.raises(LLMGatewayError):
            await _call(gw)
        assert calls == 2
    finally:
        await gw.close()


def test_build_llm_gateway_wires_new_settings():
    settings = Settings(
        llm_mode="live",
        openai_api_key="",
        openai_base_url=BASE_URL,
        openai_model="local-q-model",
        llm_allow_empty_api_key=True,
        llm_response_format="none",
        llm_max_tokens=512,
    )
    gw = build_llm_gateway(settings)
    assert isinstance(gw, OpenAICompatGateway)
    assert gw.enabled is True
    assert gw.model == "local-q-model"
    assert gw.response_format == "none"
    assert gw.max_tokens == 512

    with pytest.raises(ValueError, match="LLM_RESPONSE_FORMAT"):
        OpenAICompatGateway(
            api_key=FAKE_BEARER,
            base_url=BASE_URL,
            model="m",
            response_format="xml",
        )
