"""FastAPI application."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.agents.order_agent import OrderAgent
from app.agents.production_agent import ProductionAgent
from app.agents.sales_agent import SalesAgent
from app.api import chat, hq, meta, orders, stores
from app.config import Settings, get_settings
from app.db.session import create_engine, create_schema, create_session_factory
from app.orchestration.intent import IntentClassifier
from app.orchestration.router import AgentRouter
from app.services.llm import build_llm_gateway
from app.workflows.confirm_guard import DuplicateConfirmGuard
from app.workflows.order_approval import OrderApprovalService

DEMO_DIR = Path(__file__).parent / "demo" / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level.upper())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = create_engine(settings.database_url)
        if settings.auto_create_schema and settings.is_sqlite:
            await create_schema(engine)
        session_factory = create_session_factory(engine)
        llm = build_llm_gateway(settings)
        order_agent = OrderAgent()
        production_agent = ProductionAgent()

        app.state.settings = settings
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.llm = llm
        app.state.order_agent = order_agent
        app.state.production_agent = production_agent
        app.state.approval = OrderApprovalService(
            session_factory, DuplicateConfirmGuard(ttl_seconds=settings.confirm_dedup_ttl_seconds)
        )
        app.state.agent_router = AgentRouter(
            classifier=IntentClassifier(llm),
            order_agent=order_agent,
            sales_agent=SalesAgent(),
            production_agent=production_agent,
        )
        try:
            yield
        finally:
            await llm.close()
            await engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        summary="Rule-first intent routing, validated LLM output, and an order approval workflow.",
        lifespan=lifespan,
    )
    if settings.cors_origins_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins_list,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    for module in (meta, stores, orders, chat, hq):
        app.include_router(module.router)

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse(url="/demo/")

    if DEMO_DIR.is_dir():
        app.mount("/demo", StaticFiles(directory=DEMO_DIR, html=True), name="demo")
    return app


app = create_app()
