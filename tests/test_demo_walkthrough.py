"""The demo walkthrough script, run in process against the seeded app."""

from __future__ import annotations

import io
import random
import unicodedata

import httpx
import pytest

from scripts import demo_walkthrough as demo
from tests.conftest import STORE, http_client, running_app

STEPS = {1: 6, 2: 7, 3: 4, 4: 6, 5: 6}
ALL_STEPS = sum(STEPS.values())
# Steps that need DEMO_TOOLS=true and LLM_MODE=mock: 3-4 and 4-2 to 4-5.
DEMO_ONLY_STEPS = 5


async def walk(client, **options) -> tuple[demo.Report, str]:
    out = io.StringIO()
    report = await demo.run_walkthrough(client, store=STORE, out=out, **options)
    return report, out.getvalue()


def results(report: demo.Report) -> tuple[int, int, int]:
    return report.passed, report.failed, report.skipped


# ── every scenario passes against the real API ───────────────────────────


async def test_all_five_scenarios_pass(client):
    report, text = await walk(client)
    assert results(report) == (ALL_STEPS, 0, 0), text
    assert report.exit_code == 0
    assert f"요약: {ALL_STEPS}단계 중 PASS {ALL_STEPS}, FAIL 0, SKIP 0" in text.splitlines()[-1]


@pytest.mark.parametrize("number", sorted(STEPS))
async def test_each_scenario_runs_on_its_own(client, number):
    report, text = await walk(client, scenarios=(number,))
    assert results(report) == (STEPS[number], 0, 0), text
    assert f"시나리오 {number}." in text
    assert all(f"시나리오 {other}." not in text for other in STEPS if other != number)


# ── running it again inside the duplicate window ─────────────────────────


async def test_a_second_run_right_after_the_first_also_passes(client):
    """The fake clock never advances, so the first run's confirmations are all still in the window."""

    for _ in range(3):
        report, text = await walk(client)
        assert results(report) == (ALL_STEPS, 0, 0), text


async def test_a_rerun_that_draws_the_same_quantities_picks_other_ones(client):
    """Same random seed twice: the second run meets its own plans in the window and moves on."""

    first, first_text = await walk(client, rng=random.Random(7))
    second, second_text = await walk(client, rng=random.Random(7))
    assert results(first) == results(second) == (ALL_STEPS, 0, 0), second_text
    assert "재선택" not in first_text
    # Scenario 2 met its restored quantities; scenario 3 met all three plans it had confirmed.
    assert "중복 방지 창 안에 있는 수량 조합 1개를 건너뜀" in second_text
    assert "중복 방지 창 안에 있는 주문안 3개를 건너뜀" in second_text


# ── what the output shows ────────────────────────────────────────────────


async def test_the_output_shows_the_decision_path(client):
    _, text = await walk(client)
    for marker in [
        # scenario 1: which stage decided, and why
        "SESSION skip → RULE match(규칙 sales.channel_order_count)",
        "CONTEXT match(화면 orders -> ORDER)",
        "SESSION match(직전 의도 ORDER 승계)",
        "ORDER / ORDER_ADJUST",
        "ORDER / ORDER_RATIONALE",
        "sales_agent",
        "order_agent",
        # scenario 2: status changes and risk
        "DRAFT → RISK_CHECKED",
        "RISK_CHECKED → DRAFT",
        "RISK_CHECKED → CONFIRMED",
        "ORDER_CONFIRM_REQUEST",
        "채팅으로는 주문을 확정하지 않습니다.",
        "409 risk_check_required",
        "HIGH",
        "SHORTAGE",
        "WASTE",
        "LOW",
        # scenario 3: the duplicate window
        "DUPLICATE",
        "원 주문 ID",
        "남은 시간",
        "503 save_failed",
        # scenario 4: the guardrail
        "LLM match(가드레일 통과: TREND)",
        "BLOCK, 사유 invalid_json",
        "BLOCK, 사유 intent_not_allowed",
        "BLOCK, 사유 invalid_params",
        "BLOCK, 사유 not_json_object",
        "FALLBACK match(기본값 -> FAQ)",
        "DROP TABLE orders",
        # scenario 5: which tools ran, what they proposed, and what only a button changed
        "1. get_order_options PASS",
        "3. propose_draft_patch PASS",
        "브라우니 76개 → 66개 (-10)",
        "소금빵 67개 → 0개 (-67)",
        "예상 위험 LOW → HIGH",
        "HTTP 409 version_conflict",
        "1. get_active_draft PASS - v2 DRAFT",
        "get_inventory_cover → get_product_ranking → propose_order_draft",
        "전 점포 비교는 본사 권한에서만 조회할 수 있어",
        "X-User-Role: hq_admin",
        "2. get_hq_store_ranking PASS",
    ]:
        assert marker in text, marker
    for source in ["RULE", "CONTEXT", "SESSION", "LLM", "FALLBACK"]:
        assert any(line.split() == ["source", source] for line in text.splitlines()), source
    for mode in ["fast_path", "tool_agent", "legacy_classifier", "fallback"]:
        assert any(line.split() == ["실행", "방식", mode] for line in text.splitlines()), mode
    assert text.count("PASS") >= ALL_STEPS
    assert "FAIL  " not in text


async def test_the_output_is_plain_text_within_100_columns(client):
    _, text = await walk(client)
    for line in text.splitlines():
        assert demo.display_width(line) <= 100, line
    assert "\033" not in text  # no color unless asked for
    assert not [char for char in text if unicodedata.category(char) == "So"]  # no emoji
    # A Hangul syllable is two columns wide, so the limit is on columns, not characters.
    assert demo.display_width("가") == 2
    assert all(demo.display_width(line) <= 20 for line in demo.wrap("가나다라 마바사아 " * 9, 20))


async def test_color_is_added_only_on_request(client):
    _, text = await walk(client, scenarios=(1,), color=True)
    assert "\033[32mPASS\033[0m" in text


# ── steps that cannot run, and steps that do not match ───────────────────


async def test_demo_only_steps_are_skipped_when_demo_tools_are_off(database_url, clock):
    async with running_app(database_url, clock, DEMO_TOOLS=False) as app:
        async with http_client(app) as client:
            report, text = await walk(client)
    assert results(report) == (ALL_STEPS - DEMO_ONLY_STEPS, 0, DEMO_ONLY_STEPS), text
    assert report.exit_code == 0
    assert text.count("SKIP  서버 설정이 DEMO_TOOLS=false") == DEMO_ONLY_STEPS
    assert "실행한 단계 통과" in text.splitlines()[-1]
    for number in ["3-4", "4-2", "4-3", "4-4", "4-5"]:
        assert f"[{number}]" in text


async def test_a_live_llm_server_skips_scripted_replies_and_a_mismatch_fails_the_run(
    database_url, clock
):
    """LLM_MODE=live without a key: the LLM stage is off, so step 4-1 gets the fallback."""

    overrides = {"LLM_MODE": "live", "OPENAI_API_KEY": ""}
    async with running_app(database_url, clock, **overrides) as app:
        async with http_client(app) as client:
            report, text = await walk(client)
    assert results(report) == (ALL_STEPS - 6, 1, 5), text
    assert report.exit_code == 1
    assert text.count("SKIP  서버 설정이 LLM_MODE=live") == 5
    assert "LLM_MODE=live 이라 저장 장애 시연을 건너뜁니다" in text
    assert "503 save_failed" not in text
    assert "FAIL  source: 기대 LLM, 실제 FALLBACK" in text
    assert "FAIL 1" in text.splitlines()[-1]
    assert "실패한 단계가 있습니다" in text.splitlines()[-1]


async def test_tool_steps_are_skipped_when_a_model_picks_the_tools(database_url, clock):
    """With a live planner the tool order is the model's, so there is nothing fixed to check."""

    asked = []

    def model(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(503)

    overrides = {"LLM_MODE": "live", "LLM_ALLOW_EMPTY_API_KEY": True}
    transport = httpx.MockTransport(model)
    async with running_app(database_url, clock, llm_transport=transport, **overrides) as app:
        async with http_client(app) as client:
            report, text = await walk(client, scenarios=(5,))
    assert results(report) == (0, 0, STEPS[5]), text
    assert text.count("SKIP  서버의 도구 플래너가 live 입니다") == STEPS[5]
    assert asked == []


async def test_the_tool_scenario_leaves_one_unconfirmed_draft(client):
    """Its chat turns change nothing; its two button requests make one draft and edit it once."""

    listing = await client.get(f"/api/v1/orders/{STORE}", headers=demo.HEADERS)
    before = {order["draft_order_id"] for order in listing.json()["orders"]}
    report, text = await walk(client, scenarios=(5,))
    assert results(report) == (STEPS[5], 0, 0), text
    listing = await client.get(f"/api/v1/orders/{STORE}", headers=demo.HEADERS)
    added = [o for o in listing.json()["orders"] if o["draft_order_id"] not in before]
    assert [(order["status"], order["version"]) for order in added] == [("DRAFT", 2)]


async def test_an_unknown_store_fails_every_step_without_crashing(client):
    out = io.StringIO()
    report = await demo.run_walkthrough(client, store="S999", out=out)
    assert results(report) == (0, ALL_STEPS, 0), out.getvalue()
    assert report.exit_code == 1
    assert "404 store_not_found" in out.getvalue()


async def test_an_unreachable_server_is_reported_before_any_scenario():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    out = io.StringIO()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(refuse), base_url="http://test"
    ) as offline:
        with pytest.raises(demo.ServerUnavailable):
            await demo.run_walkthrough(offline, out=out)
    assert out.getvalue() == ""


async def test_a_server_that_stops_answering_fails_each_scenario_it_interrupts():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"llm_mode": "mock", "demo_tools": True})
        raise httpx.ReadTimeout("no answer", request=request)

    out = io.StringIO()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://test"
    ) as flaky:
        report = await demo.run_walkthrough(flaky, out=out)
    assert results(report) == (0, len(STEPS), 0), out.getvalue()
    assert report.exit_code == 1
    assert out.getvalue().count("중단, 요청 실패") == len(STEPS)


# ── command line ─────────────────────────────────────────────────────────


def test_command_line_defaults_and_options():
    defaults = demo.parse_args([])
    assert (defaults.base_url, defaults.store, defaults.scenario, defaults.no_color) == (
        "http://127.0.0.1:8000",
        "S001",
        "all",
        False,
    )
    chosen = demo.parse_args(
        ["--base-url", "http://127.0.0.1:9000", "--store", "S002", "--scenario", "3", "--no-color"]
    )
    assert (chosen.base_url, chosen.store, chosen.scenario, chosen.no_color) == (
        "http://127.0.0.1:9000",
        "S002",
        "3",
        True,
    )
    with pytest.raises(SystemExit):
        demo.parse_args(["--scenario", "6"])


def test_requests_carry_the_demo_owner_headers():
    assert demo.HEADERS == {"X-User-Role": "store_owner", "X-User-Id": "demo-owner"}
