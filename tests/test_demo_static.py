"""Static console contracts shared with the guided runs and capture scripts."""

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "app" / "demo" / "static"
FILES = ("index.html", "app.js", "styles.css")
SCENARIOS = ["ambiguity", "approval", "duplicate", "guardrail", "tools", "draftdiff"]


@pytest.mark.parametrize("name", FILES)
def test_demo_uses_text_nodes_and_local_assets(name):
    source = (STATIC / name).read_text(encoding="utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "new Function"):
        assert sink not in source
    assert not re.search(r"\beval\s*\(|\bset(?:Timeout|Interval)\s*\(\s*['\"\x60]", source)
    assert not re.search(
        r"https?://|//cdn",
        source.replace("http://www.w3.org/2000/svg", ""),
        flags=re.IGNORECASE,
    )


def test_guide_buttons_match_the_scenarios_in_order():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.findall(r'<button\b[^>]*\bdata-scenario="([^"]+)"', html) == SCENARIOS
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    definitions = js.split("const SCENARIOS = {", 1)[1].split("\n};", 1)[0]
    assert re.findall(r"^  (\w+): \{$", definitions, flags=re.MULTILINE) == SCENARIOS


def test_phase_b_action_role_and_trace_contracts():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for token in (
        "apply_draft_patch",
        "expected_version",
        "version_conflict",
        "data-tool-timeline",
        "data-execution-mode",
        "hq_admin",
    ):
        assert token in js


@pytest.mark.parametrize("asset", ("", *FILES))
async def test_demo_serves_local_files(client, asset):
    response = await client.get(f"/demo/{asset}")
    assert response.status_code == 200
    assert response.content == (STATIC / (asset or "index.html")).read_bytes()
