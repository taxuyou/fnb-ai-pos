"""LLM gateways: a live OpenAI-compatible client and a deterministic mock.

Both expose the same small interface (``enabled``, ``mode``, ``model``,
``complete``). The mock is the default: the whole service, the demo and the
tests run with no network and no API key. ``LLM_MODE=live`` switches to any
endpoint that implements ``POST /chat/completions``.
"""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic
from typing import Any

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

_VALID_RESPONSE_FORMATS = frozenset({"json_object", "none"})


class LLMNoDecision(Exception):
    """The gateway declines to classify this query.

    Not a failure: the classifier records the LLM stage as skipped and moves on
    to the keyword fallback, exactly as if no LLM were configured.
    """


class LLMGatewayError(RuntimeError):
    """Sanitized upstream or response-shape error from the live LLM gateway.

    Messages never contain endpoint URLs, API keys, or raw upstream bodies.
    """


# Per-request scripted reply for the mock gateway. The chat endpoint sets it
# when a demo request asks for a specific (possibly malformed) LLM output.
mock_reply_override: ContextVar[str | None] = ContextVar("mock_reply_override", default=None)


@dataclass(frozen=True)
class LLMCall:
    purpose: str
    system_prompt: str
    user_prompt: str


Responder = str | Callable[[LLMCall], str]

# The mock does not imitate a model. For intent classification it maps a few
# keywords to an intent so the PASS path of the guard can be seen end to end.
# Anything else it declines, so the mock never overrides the keyword fallback
# with a guess.
_MOCK_INTENT_KEYWORDS: tuple[tuple[str, str], ...] = (
    (r"(손님|고객|반응|분위기)", "TREND"),
    (r"(잘\s*나가|잘나가)", "RANKING"),
)


def _mock_intent_reply(call: LLMCall) -> str:
    query = call.user_prompt.rsplit("질의:", 1)[-1]
    for pattern, intent in _MOCK_INTENT_KEYWORDS:
        if re.search(pattern, query):
            return json.dumps({"intent": intent, "params": {}})
    raise LLMNoDecision("the mock has no scripted intent for this query")


class MockLLMGateway:
    """Scripted replies, no network. Records calls for assertions."""

    mode = "mock"
    model = "mock"
    enabled = True

    def __init__(self, responders: Mapping[str, Responder] | None = None) -> None:
        self._responders: dict[str, Responder] = {
            "intent_classification": _mock_intent_reply,
            **(responders or {}),
        }
        # Recent calls only: the gateway lives as long as the process.
        self.calls: deque[LLMCall] = deque(maxlen=200)

    async def complete(self, *, purpose: str, system_prompt: str, user_prompt: str) -> str:
        call = LLMCall(purpose, system_prompt, user_prompt)
        self.calls.append(call)
        override = mock_reply_override.get()
        if override is not None:
            return override
        responder = self._responders.get(purpose, "")
        return responder(call) if callable(responder) else responder

    async def close(self) -> None:
        """Nothing to release; present for interface parity."""


def _extract_content(response: httpx.Response) -> str:
    """Pull ``choices[0].message.content`` as a string or raise a clean error."""

    try:
        body = response.json()
    except ValueError:
        raise LLMGatewayError("LLM upstream returned invalid JSON") from None
    if not isinstance(body, dict):
        raise LLMGatewayError("LLM upstream returned unexpected response shape")
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMGatewayError("LLM upstream returned no choices")
    first = choices[0]
    if not isinstance(first, dict):
        raise LLMGatewayError("LLM upstream returned invalid choice")
    message = first.get("message")
    if not isinstance(message, dict):
        raise LLMGatewayError("LLM upstream returned invalid choice message")
    content = message.get("content")
    if not isinstance(content, str):
        raise LLMGatewayError("LLM upstream returned non-text content")
    return content


class OpenAICompatGateway:
    """Minimal client for OpenAI-compatible chat completions."""

    mode = "live"

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str,
        model: str,
        timeout_seconds: float = 15.0,
        failure_backoff_seconds: float = 20.0,
        allow_empty_api_key: bool = False,
        response_format: str = "json_object",
        max_tokens: int = 384,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        normalized_format = (response_format or "json_object").strip().lower()
        if normalized_format not in _VALID_RESPONSE_FORMATS:
            raise ValueError(
                f"Unsupported LLM_RESPONSE_FORMAT: {response_format!r} "
                "(expected 'json_object' or 'none')"
            )
        if max_tokens < 1:
            raise ValueError("LLM_MAX_TOKENS must be at least 1")

        self.api_key = (api_key or "").strip()
        self.allow_empty_api_key = bool(allow_empty_api_key)
        self.model = model
        self.enabled = bool(self.api_key) or self.allow_empty_api_key
        self.response_format = normalized_format
        self.max_tokens = max_tokens
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_seconds, connect=min(3.0, timeout_seconds)),
            transport=transport,
        )
        self._failure_backoff_seconds = failure_backoff_seconds
        self._unavailable_until = 0.0

    def _build_payload(
        self, *, system_prompt: str, user_prompt: str, include_response_format: bool
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
            "max_tokens": self.max_tokens,
        }
        if include_response_format:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _start_backoff(self) -> None:
        # Fail fast for a while instead of making every request wait on a dead upstream.
        self._unavailable_until = monotonic() + self._failure_backoff_seconds

    async def complete(self, *, purpose: str, system_prompt: str, user_prompt: str) -> str:
        """Return the assistant message text. Raises on any upstream failure."""

        if not self.enabled:
            raise LLMGatewayError("OPENAI_API_KEY is not configured")
        if monotonic() < self._unavailable_until:
            raise LLMGatewayError("LLM upstream temporarily unavailable (backing off)")

        use_response_format = self.response_format == "json_object"
        retried_transient = False
        retried_without_format = False
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

        while True:
            payload = self._build_payload(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                include_response_format=use_response_format,
            )
            try:
                response = await self._client.post(
                    "/chat/completions",
                    headers=headers,
                    json=payload,
                )
            except httpx.TimeoutException:
                if not retried_transient:
                    retried_transient = True
                    continue
                self._start_backoff()
                raise LLMGatewayError("LLM upstream request timed out") from None
            except httpx.HTTPError:
                if not retried_transient:
                    retried_transient = True
                    continue
                self._start_backoff()
                raise LLMGatewayError("LLM upstream request failed") from None

            status = response.status_code
            if status == 400 and use_response_format and not retried_without_format:
                use_response_format = False
                retried_without_format = True
                continue
            if status == 429:
                if not retried_transient:
                    retried_transient = True
                    continue
                raise LLMGatewayError("LLM upstream returned HTTP 429")
            if 500 <= status <= 599:
                if not retried_transient:
                    retried_transient = True
                    continue
                self._start_backoff()
                raise LLMGatewayError(f"LLM upstream returned HTTP {status}")
            if not (200 <= status < 300):
                # 4xx client errors do not trip the global circuit breaker.
                raise LLMGatewayError(f"LLM upstream returned HTTP {status}")

            content = _extract_content(response)
            self._unavailable_until = 0.0
            return content

    async def close(self) -> None:
        await self._client.aclose()


def build_llm_gateway(settings: Settings) -> MockLLMGateway | OpenAICompatGateway:
    """Return the gateway selected by ``LLM_MODE`` (``mock`` or ``live``)."""

    mode = settings.llm_mode.strip().lower()
    if mode == "mock":
        return MockLLMGateway()
    if mode == "live":
        gateway = OpenAICompatGateway(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=settings.openai_model,
            timeout_seconds=settings.llm_timeout_seconds,
            allow_empty_api_key=settings.llm_allow_empty_api_key,
            response_format=settings.llm_response_format,
            max_tokens=settings.llm_max_tokens,
        )
        if not gateway.enabled:
            logger.warning(
                "LLM_MODE=live but OPENAI_API_KEY is empty and LLM_ALLOW_EMPTY_API_KEY is false; "
                "live LLM calls are disabled"
            )
        return gateway
    raise ValueError(f"Unsupported LLM_MODE: {settings.llm_mode!r} (expected 'mock' or 'live')")
