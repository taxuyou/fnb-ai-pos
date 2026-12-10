"""The landing page and the three independently built consoles."""

from html import unescape
from urllib.parse import urlsplit

import pytest

from app import ui
from tests.conftest import OWNER, http_client, running_app

PROJECTS = {"pos": "pip-pos", "hq": "hq-pos", "mobile": "pip-mobile"}
ASSET = "assets/app-abc123.js"


def build(directory, prefix):
    (directory / "assets").mkdir(parents=True)
    (directory / "index.html").write_text(f"<h1>{prefix}</h1>", encoding="utf-8")
    (directory / ASSET).write_bytes(b"export default 1;")


@pytest.fixture
async def ui_client(tmp_path, monkeypatch, database_url, clock):
    root = tmp_path / "dist"
    for prefix in PROJECTS:
        build(root / prefix, prefix)
    monkeypatch.setenv("UI_DIST_ROOT", str(root))
    async with running_app(database_url, clock) as app, http_client(app) as client:
        yield client


@pytest.mark.parametrize("prefix", PROJECTS)
async def test_console_serves_index_assets_and_spa_paths(ui_client, prefix):
    redirect = await ui_client.get(f"/{prefix}", follow_redirects=False)
    assert redirect.status_code == 307
    assert urlsplit(redirect.headers["location"]).path == f"/{prefix}/"
    for path in ("", "index.html", "sales", "reports/sales"):
        response = await ui_client.get(f"/{prefix}/{path}")
        assert response.status_code == 200
        assert response.text == f"<h1>{prefix}</h1>"
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"
    asset = await ui_client.get(f"/{prefix}/{ASSET}")
    assert asset.status_code == 200
    assert asset.content == b"export default 1;"
    assert "javascript" in asset.headers["content-type"]
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    for missing in ("assets/missing.js", "missing.css"):
        assert (await ui_client.get(f"/{prefix}/{missing}")).status_code == 404


async def test_console_keeps_files_inside_its_build_directory(ui_client, tmp_path):
    root = tmp_path / "dist"
    outside = root / "outside.txt"
    outside.write_text("outside the console", encoding="utf-8")
    (root / "hq" / "link.txt").symlink_to(outside)
    for path in ("/hq/%2E%2E/outside.txt", "/hq/%2e%2e%2foutside.txt", "/hq/link.txt"):
        response = await ui_client.get(path)
        assert response.status_code == 404
        assert outside.read_text() not in response.text
    (root / "hq" / "index.html").unlink()
    (root / "hq" / "index.html").symlink_to(outside)
    response = await ui_client.get("/hq/sales")
    assert response.status_code == 503
    assert outside.read_text() not in response.text


async def test_landing_links_and_existing_routes(ui_client):
    landing = await ui_client.get("/")
    assert landing.status_code == 200
    assert "<title>F&B AI POS</title>" in unescape(landing.text)
    assert "가상 데이터로 만든 데모" in landing.text
    assert "빌드 필요" not in landing.text
    for path in ("/pos/", "/hq/", "/mobile/", "/demo/", "/docs"):
        assert f'href="{path}"' in landing.text
    for path in ("/api/v1/stores", "/health", "/demo/", "/docs"):
        assert (await ui_client.get(path, headers=OWNER)).status_code == 200
    schema = (await ui_client.get("/openapi.json")).json()["paths"]
    assert "/" not in schema
    assert not any(path.startswith(("/pos", "/hq", "/mobile")) for path in schema)


async def test_missing_builds_provide_commands_and_update_after_build(
    tmp_path, database_url, clock
):
    root = tmp_path / "dist"
    async with (
        running_app(database_url, clock, UI_DIST_ROOT=str(root)) as app,
        http_client(app) as client,
    ):
        for prefix, project in PROJECTS.items():
            response = await client.get(f"/{prefix}/sales")
            assert response.status_code == 503
            assert response.headers["content-type"].startswith("text/html")
            assert "이 화면은 아직 빌드되지 않았습니다" in response.text
            assert f"cd frontend/{project} && npm ci && npm run build" in unescape(response.text)
        assert (await client.get("/")).text.count("빌드 필요") == 3
        build(root / "pos", "pos")
        assert (await client.get("/pos/sales")).status_code == 200
        assert (await client.get("/")).text.count("빌드 필요") == 2


async def test_default_builds_use_the_project_directories(
    monkeypatch, tmp_path, database_url, clock
):
    monkeypatch.setattr(ui, "FRONTEND", tmp_path)
    for prefix, project in PROJECTS.items():
        build(tmp_path / project / "dist", prefix)
    async with (
        running_app(database_url, clock, UI_DIST_ROOT=None) as app,
        http_client(app) as client,
    ):
        for prefix in PROJECTS:
            response = await client.get(f"/{prefix}/")
            assert response.text == f"<h1>{prefix}</h1>"
