"""Runtime settings, read from environment variables (and ``.env`` if present)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration in one place. Every field has a runnable default."""

    app_name: str = "F&B AI POS"

    # PostgreSQL in Docker (postgresql+asyncpg://...). The SQLite default lets
    # the server and the tests run on a machine with nothing else installed.
    database_url: str = Field(default="sqlite+aiosqlite:///./fnb_ai_pos.db", alias="DATABASE_URL")
    # Create tables at startup. Meant for SQLite; PostgreSQL uses Alembic.
    auto_create_schema: bool = Field(default=True, alias="AUTO_CREATE_SCHEMA")

    # mock: deterministic in-process replies, no network, no API key.
    # live: any OpenAI-compatible /chat/completions endpoint.
    llm_mode: str = Field(default="mock", alias="LLM_MODE")
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    openai_base_url: str = Field(default="https://api.openai.com/v1", alias="OPENAI_BASE_URL")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")
    llm_timeout_seconds: float = Field(default=15.0, alias="LLM_TIMEOUT_SECONDS")
    llm_allow_empty_api_key: bool = Field(default=False, alias="LLM_ALLOW_EMPTY_API_KEY")
    llm_response_format: str = Field(default="json_object", alias="LLM_RESPONSE_FORMAT")
    llm_max_tokens: int = Field(default=384, ge=1, alias="LLM_MAX_TOKENS")
    # live only: let the model write a short summary of the tool results. Every
    # figure in it is checked against those results; off means the fixed wording.
    llm_enable_nlg_summary: bool = Field(default=False, alias="LLM_ENABLE_NLG_SUMMARY")

    # Window in which a repeated confirmation of the same order plan is a duplicate.
    confirm_dedup_ttl_seconds: float = Field(default=30.0, alias="CONFIRM_DEDUP_TTL_SECONDS")

    # Demo-only switches used by /demo and scripts/demo_walkthrough.py:
    # a scripted mock-LLM reply per chat request and a simulated save failure
    # on confirm. Turn off outside a demo.
    demo_tools: bool = Field(default=True, alias="DEMO_TOOLS")
    ui_dist_root: str | None = Field(default=None, alias="UI_DIST_ROOT")

    cors_origins: str = Field(default="", alias="CORS_ORIGINS")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
