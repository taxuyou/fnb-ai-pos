"""Serve the built consoles and the application landing page."""

from __future__ import annotations

import re
import stat
from pathlib import Path
from string import Template

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

PROJECTS = {"pos": "pip-pos", "hq": "hq-pos", "mobile": "pip-mobile"}
FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
HASHED_ASSET = re.compile(r"-[a-zA-Z0-9_-]{6,}\.[^/]+$")
BUILD_BADGE = '<span class="badge">빌드 필요</span>'

LANDING = Template("""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>F&amp;B AI POS</title><link rel="icon" href="data:,">
<style>
*{box-sizing:border-box}body{margin:0;background:#f7f6f2;color:#282820;font:1rem/1.6 system-ui,sans-serif}
main{max-width:44rem;margin:5vh auto;padding:1.5rem}h1{margin:0;font-size:2.25rem}p{margin:.25rem 0 2rem}
ul{list-style:none;padding:0;border-top:1px solid #cac8bf}li{border-bottom:1px solid #cac8bf;padding:1rem 0}
a{color:#16533f;font-size:1.15rem;font-weight:700;text-underline-offset:.2em}small{display:block;color:#50534c}
.badge{margin-inline-start:.6rem;color:#784a0b;font-size:.85rem}
</style></head><body><main><h1>F&amp;B AI POS</h1><p>가상 데이터로 만든 데모입니다.</p>
<nav aria-label="화면 선택"><ul>
<li><a href="/pos/">점주 콘솔</a>$pos<small>점포의 매출과 재고를 조회하고 발주를 관리합니다.</small></li>
<li><a href="/hq/">본사 콘솔</a>$hq<small>여러 점포의 실적과 알림, 발주 현황을 비교합니다.</small></li>
<li><a href="/mobile/">점주 모바일</a>$mobile<small>휴대전화에서 점포 현황과 알림을 확인합니다.</small></li>
<li><a href="/demo/">트레이스·진단 콘솔</a><small>대화의 판단 단계와 도구 호출 기록을 살펴봅니다.</small></li>
<li><a href="/docs">API 문서</a><small>요청 형식과 응답 필드를 확인합니다.</small></li>
</ul></nav></main></body></html>""")

BUILD_NEEDED = Template("""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<title>빌드 필요</title><link rel="icon" href="data:,"></head><body><main><h1>이 화면은 아직 빌드되지 않았습니다.</h1>
<p><code>cd frontend/$project &amp;&amp; npm ci &amp;&amp; npm run build</code></p></main></body></html>""")


class BuiltScreen(StaticFiles):
    def __init__(self, directory: Path, project: str) -> None:
        super().__init__(directory=directory, check_dir=False)
        self.build_notice = BUILD_NEEDED.substitute(project=project)

    async def check_config(self) -> None:
        """A build may appear after startup. Check its index on each request."""

    def is_built(self) -> bool:
        _, info = self.lookup_path("index.html")
        return info is not None and stat.S_ISREG(info.st_mode)

    async def get_response(self, path: str, scope: Scope) -> Response:
        if scope["method"] not in {"GET", "HEAD"}:
            raise HTTPException(405)
        if ".." in Path(path).parts or "\x00" in path:
            raise HTTPException(404)
        if not await run_in_threadpool(self.is_built):
            return HTMLResponse(
                self.build_notice, status_code=503, headers={"Cache-Control": "no-cache"}
            )

        if path == ".":
            path = "index.html"
        try:
            response = await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or Path(path).suffix or path.startswith("assets/"):
                raise
            path = "index.html"
            response = await super().get_response(path, scope)
        if path == "index.html":
            response.headers["Cache-Control"] = "no-cache"
        elif path.startswith("assets/") and HASHED_ASSET.search(Path(path).name):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def mount_ui(app: FastAPI, dist_root: str | None) -> None:
    screens = {}
    for prefix, project in PROJECTS.items():
        directory = Path(dist_root) / prefix if dist_root else FRONTEND / project / "dist"
        screens[prefix] = BuiltScreen(directory, project)
        app.mount(f"/{prefix}", screens[prefix], name=prefix)

    @app.get("/", include_in_schema=False, response_class=HTMLResponse)
    def landing() -> str:
        return LANDING.substitute(
            {prefix: "" if screen.is_built() else BUILD_BADGE for prefix, screen in screens.items()}
        )
