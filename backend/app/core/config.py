"""Application settings, loaded from environment variables (prefix ``RESOLVEAI_``) and ``.env``."""

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RESOLVEAI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ResolveAI API"
    app_version: str = "0.1.0"
    environment: Environment = Environment.LOCAL
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = False
    api_v1_prefix: str = "/api/v1"
    # Job queue broker. Inside Docker Compose this is redis://redis:6379/0 (set in compose.yaml).
    redis_url: str = "redis://localhost:6379/0"
    # RFC 9457 "type" URIs resolve to the documented error catalogue (a location we control).
    problem_type_base_url: str = (
        "https://github.com/Ihtisham001/ResolveAI/blob/main/docs/API_DESIGN.md#"
    )

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def docs_enabled(self) -> bool:
        """Interactive API docs are disabled in production to reduce exposed surface."""
        return not self.is_production


@lru_cache
def get_settings() -> Settings:
    return Settings()
