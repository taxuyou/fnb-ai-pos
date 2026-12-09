"""Offline end-to-end classification of the versioned utterance set."""

import json
from pathlib import Path

import pytest

from app.orchestration.intent import IntentClassifier
from app.seed import PRODUCTS
from app.services.llm import MockLLMGateway
from tests.conftest import SEED_TODAY

CASES = [
    json.loads(line)
    for line in (Path(__file__).parent / "data" / "golden_utterances.jsonl")
    .read_text()
    .splitlines()
]
CATALOG = [{"name": name, "is_orderable": orderable} for _, name, _, _, orderable, _ in PRODUCTS]


def test_case_count_and_unique_ids():
    assert len(CASES) >= 80
    assert len({case["id"] for case in CASES}) == len(CASES)


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
async def test_golden_utterance(case):
    responders = {}
    if "mock_reply" in case:
        responders["intent_classification"] = json.dumps(case["mock_reply"])
    llm = MockLLMGateway(responders)
    result = await IntentClassifier(llm).classify(
        case["utterance"],
        today=SEED_TODAY,
        products=CATALOG,
        context=case.get("context"),
        recent_messages=case.get("history"),
        active_draft=case.get("active_draft"),
    )
    assert (result.intent, result.sub_intent, result.source) == (
        case["intent"],
        case["sub_intent"],
        case["source"],
    )
    assert result.params == case["params"]
    assert [
        {"name": item["name"], "value": item["value"]} for item in result.ignored_params
    ] == case.get("ignored_params", [])
    assert all(item["reason"] for item in result.ignored_params)
    if "ignored_reasons" in case:
        assert [item["reason"] for item in result.ignored_params] == case["ignored_reasons"]
    if "llm_called" in case:
        assert bool(llm.calls) == case["llm_called"]
    if "response_reason" in case:
        assert result.trace.response_reason == case["response_reason"]
    if result.source == "LLM":
        assert len(llm.calls) == 1
        assert result.trace.llm["guard"]["verdict"] == "PASS"
