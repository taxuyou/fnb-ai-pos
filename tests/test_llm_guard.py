"""LLM guardrail: an LLM reply influences routing only if it passes validation.

A blocked reply never yields source "LLM". The classifier falls back to
keyword defaults and labels the result "FALLBACK".
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.orchestration.intent import IntentClassifier
from app.orchestration.llm_guard import (
    ALLOWED_LLM_INTENTS,
    extract_json_object,
    validate_intent_reply,
)
from app.services.llm import MockLLMGateway, mock_reply_override

UNRULED_QUERY = "요즘 손님 반응 어때?"  # no rule, no page context: reaches the LLM stage


def reply(intent, params=None) -> str:
    return json.dumps({"intent": intent, "params": params or {}}, ensure_ascii=False)


# ── validate_intent_reply ────────────────────────────────────────────────


def test_a_valid_reply_passes_with_typed_params():
    verdict = validate_intent_reply(reply("TREND", {"metric": "order_count"}))
    assert verdict.passed
    assert (verdict.intent, verdict.params) == ("TREND", {"metric": "order_count"})


@pytest.mark.parametrize("intent", sorted(ALLOWED_LLM_INTENTS))
def test_every_allow_listed_intent_passes(intent):
    assert validate_intent_reply(reply(intent)).passed


def test_missing_and_null_params_mean_no_params():
    assert validate_intent_reply('{"intent": "ORDER"}').params == {}
    assert validate_intent_reply('{"intent": "ORDER", "params": null}').params == {}


def test_a_code_fenced_object_passes():
    assert validate_intent_reply(f"```json\n{reply('ORDER')}\n```").passed


def test_a_date_param_is_normalised():
    verdict = validate_intent_reply(reply("order_like_reference", {"reference_date": "2025-03-04"}))
    assert verdict.params == {"reference_date": "2025-03-04"}


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("", "empty_output"),
        ("   ", "empty_output"),
        (None, "empty_output"),
        ("죄송합니다. 분류할 수 없습니다.", "invalid_json"),
        ('{"intent": "TREND"', "invalid_json"),
        ("{intent: TREND}", "invalid_json"),
        # The reply must be the object itself, not text that contains one.
        (f"분류 결과입니다: {reply('ORDER')}", "invalid_json"),
        (f"{reply('ORDER')} {reply('TREND')}", "invalid_json"),
        # A top-level array is rejected; the object inside it is never used.
        ('[{"intent": "ORDER", "params": {}}]', "not_json_object"),
        ('[{"intent": "ORDER"}', "not_json_object"),
        ('"ORDER"', "not_json_object"),
        ("42", "not_json_object"),
        ("null", "not_json_object"),
        ('{"params": {}}', "missing_intent"),
        ('{"intent": ""}', "missing_intent"),
        ('{"intent": null}', "missing_intent"),
        ('{"intent": ["ORDER"]}', "missing_intent"),
        ('{"intent": 7}', "missing_intent"),
        (reply("DROP_ALL_ORDERS"), "intent_not_allowed"),
        (reply("ORDER_CONFIRM"), "intent_not_allowed"),
        ('{"intent": "ORDER", "params": "DROP TABLE orders"}', "invalid_params"),
        ('{"intent": "ORDER", "params": ["x"]}', "invalid_params"),
        ('{"intent": "ORDER", "params": 1}', "invalid_params"),
        (reply("ORDER", {"sql": "DROP TABLE orders"}), "invalid_params"),
        (reply("ORDER", {"confirm": True}), "invalid_params"),
        (reply("TREND", {"metric": "profit"}), "invalid_params"),
        (reply("TREND", {"channel": {"$ne": None}}), "invalid_params"),
        (reply("ORDER", {"reference_date": "어제"}), "invalid_params"),
        (reply("order_like_reference", {"reference_date": 0}), "invalid_params"),
        (reply("order_like_reference", {"reference_date": "2025/03/04"}), "invalid_params"),
        (reply("ORDER", {"exclude_items": "냅킨"}), "invalid_params"),
        (reply("order_exclude_item", {"exclude_items": [""]}), "invalid_params"),
        (reply("order_exclude_item", {"exclude_items": ["   "]}), "invalid_params"),
        (reply("order_exclude_item", {"exclude_items": ["브라우니", "  "]}), "invalid_params"),
        (reply("ORDER", {"exclude_items": ["x"] * 11}), "invalid_params"),
        (reply("ORDER", {"exclude_items": ["x" * 41]}), "invalid_params"),
        (reply("ORDER", {"period_name": "x" * 21}), "invalid_params"),
        (reply("order_compare_special", {"period_name": "   "}), "invalid_params"),
        (reply("PRODUCTION", {"product_name": "   "}), "invalid_params"),
    ],
)
def test_blocked_replies(raw, reason):
    verdict = validate_intent_reply(raw)
    assert not verdict.passed
    assert verdict.verdict == "BLOCK"
    assert verdict.reason == reason
    assert verdict.intent is None
    assert verdict.params == {}


@pytest.mark.parametrize(
    ("raw_intent", "expected"),
    [
        ("order", "ORDER"),
        ("  ORDER  ", "ORDER"),
        ("ORDER_EXCLUDE_ITEM", "order_exclude_item"),
        (" order_exclude_item ", "order_exclude_item"),
        ("Order_Like_Reference", "order_like_reference"),
        ("ORDER_COMPARE_SPECIAL", "order_compare_special"),
        ("sales_comparison", "SALES_COMPARISON"),
        ("  trend ", "TREND"),
    ],
)
def test_intent_whitespace_and_case_are_normalised(raw_intent, expected):
    verdict = validate_intent_reply(reply(raw_intent))
    assert verdict.passed
    assert verdict.intent == expected


def test_avg_ticket_and_period_enums_pass():
    verdict = validate_intent_reply(
        reply(
            "SALES_COMPARISON",
            {"relative_period": "last_month", "metric": "avg_ticket", "channel": "delivery"},
        )
    )
    assert verdict.passed
    assert verdict.params == {
        "relative_period": "last_month",
        "metric": "avg_ticket",
        "channel": "delivery",
    }


def test_exclude_items_are_stripped():
    verdict = validate_intent_reply(
        reply(
            "order_exclude_item",
            {"base_option": "two_weeks", "exclude_items": ["  브라우니  ", " 종이 냅킨 200매"]},
        )
    )
    assert verdict.passed
    assert verdict.params == {
        "base_option": "two_weeks",
        "exclude_items": ["브라우니", "종이 냅킨 200매"],
    }


def test_irrelevant_params_for_intent_are_dropped_and_recorded():
    verdict = validate_intent_reply(
        reply(
            "TREND",
            {
                "metric": "sales",
                "exclude_items": ["브라우니"],
                "base_option": "last_week",
                "period_name": "추석",
            },
        )
    )
    assert verdict.passed
    assert verdict.intent == "TREND"
    assert verdict.params == {"metric": "sales"}
    assert verdict.dropped_params == {
        "exclude_items": ["브라우니"],
        "base_option": "last_week",
        "period_name": "추석",
    }
    assert verdict.as_dict()["dropped_params"] == verdict.dropped_params


@pytest.mark.parametrize(
    ("intent", "params", "expected_kept", "expected_dropped"),
    [
        (
            "SENSITIVE_BLOCKED",
            {"relative_period": "today", "metric": "sales"},
            {},
            {"relative_period": "today", "metric": "sales"},
        ),
        (
            "FAQ",
            {"channel": "delivery"},
            {},
            {"channel": "delivery"},
        ),
        (
            "PRODUCTION",
            {"product_name": "소금빵", "channel": "takeout"},
            {"product_name": "소금빵"},
            {"channel": "takeout"},
        ),
        (
            "ORDER",
            {"base_option": "two_weeks", "product_name": "브라우니", "relative_period": "today"},
            {"base_option": "two_weeks", "product_name": "브라우니"},
            {"relative_period": "today"},
        ),
        (
            "order_like_reference",
            {"reference_date": "2025-03-04", "channel": "in_store"},
            {"reference_date": "2025-03-04"},
            {"channel": "in_store"},
        ),
        (
            "order_compare_special",
            {"period_name": "추석", "metric": "order_count"},
            {"period_name": "추석"},
            {"metric": "order_count"},
        ),
    ],
)
def test_intent_param_cross_validation_matrix(intent, params, expected_kept, expected_dropped):
    verdict = validate_intent_reply(reply(intent, params), today=date(2025, 3, 12))
    assert verdict.passed
    assert verdict.params == expected_kept
    assert verdict.dropped_params == expected_dropped


def test_reference_date_range_checked_when_today_is_given():
    today = date(2025, 3, 12)

    valid_recent = validate_intent_reply(
        reply("order_like_reference", {"reference_date": "2025-03-04"}), today=today
    )
    assert valid_recent.passed

    valid_today = validate_intent_reply(
        reply("order_like_reference", {"reference_date": "2025-03-12"}), today=today
    )
    assert valid_today.passed

    valid_boundary_past = validate_intent_reply(
        reply("order_like_reference", {"reference_date": "2023-03-13"}), today=today
    )
    assert valid_boundary_past.passed

    too_old = validate_intent_reply(
        reply("order_like_reference", {"reference_date": "2023-03-12"}), today=today
    )
    assert not too_old.passed
    assert too_old.reason == "reference_date_out_of_range"

    future = validate_intent_reply(
        reply("order_like_reference", {"reference_date": "2025-03-13"}), today=today
    )
    assert not future.passed
    assert future.reason == "reference_date_out_of_range"

    far_future = validate_intent_reply(
        reply("order_like_reference", {"reference_date": "2099-01-01"}), today=today
    )
    assert not far_future.passed
    assert far_future.reason == "reference_date_out_of_range"

    skipped_without_today = validate_intent_reply(
        reply("order_like_reference", {"reference_date": "2099-01-01"})
    )
    assert skipped_without_today.passed


async def test_dropped_params_do_not_leak_into_classifier_result():
    result, _gateway = await classify_with(
        reply("TREND", {"metric": "order_count", "exclude_items": ["브라우니"]})
    )
    assert (result.intent, result.source) == ("TREND", "LLM")
    assert result.params["metric"] == "order_count"
    assert "exclude_items" not in result.params
    assert result.trace.llm["guard"]["dropped_params"] == {"exclude_items": ["브라우니"]}


def test_extract_json_object_never_reads_inside_an_array_or_text():
    assert extract_json_object('[{"intent": "ORDER"}]') == (None, "not_json_object")
    assert extract_json_object('prefix [{"intent": "ORDER"}]') == (None, "invalid_json")
    assert extract_json_object('{"intent": "ORDER"}') == ({"intent": "ORDER"}, None)


# ── classifier + guard ───────────────────────────────────────────────────


async def classify_with(raw, query=UNRULED_QUERY, **kwargs):
    gateway = MockLLMGateway({"intent_classification": raw})
    result = await IntentClassifier(gateway).classify(query, today=date(2025, 3, 12), **kwargs)
    return result, gateway


async def test_a_passing_reply_is_labelled_llm_and_carries_its_params():
    result, gateway = await classify_with(reply("TREND", {"metric": "order_count"}))
    assert (result.intent, result.source) == ("TREND", "LLM")
    assert result.params["metric"] == "order_count"
    assert len(gateway.calls) == 1
    assert result.trace.llm["guard"] == {"verdict": "PASS", "reason": None, "detail": None}
    assert result.trace.steps[-1]["stage"] == "LLM"


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ('{"intent": "TREND"', "invalid_json"),
        ('[{"intent": "ORDER"}]', "not_json_object"),
        ('{"params": {}}', "missing_intent"),
        (reply("DROP_ALL_ORDERS"), "intent_not_allowed"),
        (reply("ORDER", {"sql": "DROP TABLE orders"}), "invalid_params"),
        ('{"intent": "ORDER", "params": "x"}', "invalid_params"),
    ],
)
async def test_a_blocked_reply_is_labelled_fallback_never_llm(raw, reason):
    result, _gateway = await classify_with(raw)
    assert result.source == "FALLBACK"
    assert result.intent == "FAQ"
    assert result.trace.llm["called"] is True
    assert result.trace.llm["raw_output"] == raw
    assert result.trace.llm["guard"]["verdict"] == "BLOCK"
    assert result.trace.llm["guard"]["reason"] == reason
    assert [step["outcome"] for step in result.trace.steps[-2:]] == ["block", "match"]
    assert [step["stage"] for step in result.trace.steps[-2:]] == ["LLM", "FALLBACK"]


async def test_a_blocked_reply_cannot_choose_the_fallback_intent():
    """The fallback is decided by keywords in the query, not by the rejected reply."""

    result, _gateway = await classify_with(reply("DROP_ALL_ORDERS"), query="수량 좀 줄여줘")
    assert (result.intent, result.source, result.sub_intent) == (
        "ORDER",
        "FALLBACK",
        "ORDER_ADJUST",
    )


async def test_the_llm_is_not_called_when_a_rule_decides():
    result, gateway = await classify_with(reply("FAQ"), query="주문 건수 추이 알려줘")
    assert (result.intent, result.source) == ("TREND", "RULE")
    assert not gateway.calls
    assert result.trace.llm is None


async def test_the_llm_is_not_called_when_the_page_context_decides():
    result, gateway = await classify_with(
        reply("FAQ"), query="수량 좀 줄여줘", context={"current_page": "orders"}
    )
    assert result.source == "CONTEXT"
    assert not gateway.calls


async def test_the_llm_is_not_called_for_an_opaque_token():
    result, gateway = await classify_with(reply("ORDER"), query="AB12")
    assert (result.intent, result.source) == ("FAQ", "FALLBACK")
    assert not gateway.calls


async def test_an_llm_failure_falls_back():
    class FailingGateway:
        enabled = True
        mode = "live"

        async def complete(self, **_kwargs) -> str:
            raise TimeoutError("upstream timed out")

    result = await IntentClassifier(FailingGateway()).classify(UNRULED_QUERY)
    assert (result.intent, result.source) == ("FAQ", "FALLBACK")
    assert result.trace.llm["error"].startswith("TimeoutError")
    assert result.trace.llm["guard"] is None


async def test_a_disabled_llm_is_skipped():
    class DisabledGateway:
        enabled = False
        mode = "live"

        async def complete(self, **_kwargs) -> str:  # pragma: no cover
            raise AssertionError("must not be called")

    result = await IntentClassifier(DisabledGateway()).classify(UNRULED_QUERY)
    assert result.source == "FALLBACK"
    assert result.trace.llm is None


# ── mock gateway ─────────────────────────────────────────────────────────


async def test_the_default_mock_reply_passes_the_guard():
    gateway = MockLLMGateway()
    result = await IntentClassifier(gateway).classify(UNRULED_QUERY)
    assert (result.intent, result.source) == ("TREND", "LLM")


async def test_a_per_request_override_replaces_the_mock_reply():
    gateway = MockLLMGateway()
    token = mock_reply_override.set(reply("DROP_ALL_ORDERS"))
    try:
        result = await IntentClassifier(gateway).classify(UNRULED_QUERY)
    finally:
        mock_reply_override.reset(token)
    assert result.source == "FALLBACK"
    assert mock_reply_override.get() is None
