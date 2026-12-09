"""Shared fixtures.

Every test runs against a freshly created and seeded database. The default
is a throwaway SQLite file; set ``TEST_DATABASE_URL`` to run the same suite
against PostgreSQL. No test needs a network connection or an API key.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date

import httpx
import pytest
from fastapi import FastAPI

from app.config import Settings
from app.db.models import Base
from app.db.session import create_engine, create_session_factory
from app.main import create_app
from app.seed import seed_database
from app.workflows.confirm_guard import DuplicateConfirmGuard

SEED_TODAY = date(2025, 3, 12)  # a Wednesday; the seeded sales end on 2025-03-11
STORE = "S001"
OWNER = {"X-User-Role": "store_owner", "X-User-Id": "owner-1"}
HQ = {"X-User-Role": "hq_admin", "X-User-Id": "hq-1"}


class FakeClock:
    """Manually advanced monotonic clock for the duplicate guard."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


async def _reset_and_seed(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        await seed_database(create_session_factory(engine), today=SEED_TODAY)
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def sqlite_template(tmp_path_factory):
    """A seeded SQLite file built once; each test works on its own copy."""

    path = tmp_path_factory.mktemp("template") / "seeded.db"
    asyncio.run(_reset_and_seed(f"sqlite+aiosqlite:///{path}"))
    return path


@pytest.fixture
async def database_url(tmp_path, sqlite_template) -> str:
    external = os.environ.get("TEST_DATABASE_URL")
    if external:
        await _reset_and_seed(external)
        return external
    path = tmp_path / "test.db"
    shutil.copyfile(sqlite_template, path)
    return f"sqlite+aiosqlite:///{path}"


@asynccontextmanager
async def running_app(
    database_url: str,
    clock: FakeClock,
    *,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    **overrides,
) -> AsyncIterator[FastAPI]:
    """Start the app on a seeded database and put the duplicate guard on a fake clock.

    ``llm_transport`` scripts the model endpoint of a ``LLM_MODE=live`` app.
    """

    values = {
        "DATABASE_URL": database_url,
        "AUTO_CREATE_SCHEMA": False,
        "LLM_MODE": "mock",
        "DEMO_TOOLS": True,
        **overrides,
    }
    settings = Settings(_env_file=None, **values)
    app = create_app(settings, llm_transport=llm_transport)
    async with app.router.lifespan_context(app):
        app.state.approval.guard = DuplicateConfirmGuard(
            ttl_seconds=settings.confirm_dedup_ttl_seconds, clock=clock
        )
        yield app


@asynccontextmanager
async def http_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def app(database_url: str, clock: FakeClock) -> AsyncIterator[FastAPI]:
    async with running_app(database_url, clock) as application:
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with http_client(app) as http:
        yield http


@pytest.fixture
def approval(app: FastAPI):
    return app.state.approval
