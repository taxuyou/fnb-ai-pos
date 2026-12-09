"""LLM gateways: a live OpenAI-compatible client and a deterministic mock.

Both expose the same small interface (``enabled``, ``mode``, ``complete``).
The mock is the default: the whole service, the demo and the tests run with
no network and no API key. ``LLM_MODE=live`` switches to any endpoint that
implements ``POST /chat/completions``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic

import httpx

from app.config import Settings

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
_MOCK_INTENT_KEYWORDS: tuple[tuple[str, str], ...] = (
    (r"(손님|고객|반응|분위기)", "TREND"),
    (r"(잘\s*나가|잘나가)", "RANKING"),
)


def _mock_intent_reply(call: LLMCall) -> str:
    query = call.user_prompt.rsplit("질의:", 1)[-1]
    for pattern, intent in _MOCK_INTENT_KEYWORDS:
        if re.search(pattern, query):
            return json.dumps({"intent": intent, "params": {}})
    return json.dumps({"intent": "FAQ", "params": {}})


class MockLLMGateway:
    """Scripted replies, no network. Records calls for assertions."""

    mode = "mock"
    enabled = True

    def __init__(self, responders: Mapping[str, Responder] | None = None) -> None:
        self._responders: dict[str, Responder] = {
            "intent_classification": _mock_intent_reply,
            **(responders or {}),
        }
        self.calls: list[LLMCall] = []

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
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = model
        self.enabled = bool(self.api_key)
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_seconds, connect=min(3.0, timeout_seconds)),
        )
        self._failure_backoff_seconds = failure_backoff_seconds
        self._unavailable_until = 0.0

    async def complete(self, *, purpose: str, system_prompt: str, user_prompt: str) -> str:
        """Return the assistant message text. Raises on any upstream failure."""

        if not self.enabled:
            raise RuntimeError("OPENAI_API_KEY is not configured")
        if monotonic() < self._unavailable_until:
            raise RuntimeError("LLM upstream temporarily unavailable (backing off)")
        try:
            response = await self._client.post(
                "/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0,
                    "max_tokens": 200,
                    "response_format": {"type": "json_object"},
                },
            )
            response.raise_for_status()
            message = response.json()["choices"][0]["message"]
        except Exception:
            # Fail fast for a while instead of making every request wait on a dead upstream.
            self._unavailable_until = monotonic() + self._failure_backoff_seconds
            raise
        self._unavailable_until = 0.0
        return str(message.get("content") or "")

    async def close(self) -> None:
        await self._client.aclose()


def build_llm_gateway(settings: Settings) -> MockLLMGateway | OpenAICompatGateway:
    """Return the gateway selected by ``LLM_MODE`` (``mock`` or ``live``)."""

    mode = settings.llm_mode.strip().lower()
    if mode == "mock":
        return MockLLMGateway()
    if mode == "live":
        return OpenAICompatGateway(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=settings.openai_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise ValueError(f"Unsupported LLM_MODE: {settings.llm_mode!r} (expected 'mock' or 'live')")
