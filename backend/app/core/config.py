"""Application settings, loaded from environment variables (prefix ``RESOLVEAI_``) and ``.env``."""

from enum import StrEnum
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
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

    # ---- Database ----
    # Runtime connection as the least-privilege app role (resolveai_app). SecretStr keeps the
    # password out of logs, reprs and error messages.
    database_url: SecretStr | None = None
    # Owner role (resolveai_owner); used ONLY by Alembic migrations and the model-registry operator
    # command (python -m app.modules.ml_models). Never given to the API/worker.
    migration_database_url: SecretStr | None = None
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_timeout_seconds: float = 10.0
    # Recycle connections periodically (protects against server-side idle disconnects).
    db_pool_recycle_seconds: int = 1800

    # ---- Authentication (P2-T2; SECURITY_DESIGN.md §2) ----
    # HS256 signing secret for access tokens: at least 32 bytes of random data, e.g.
    # `openssl rand -hex 32`. Required in production. Rotating it invalidates every access token
    # (they live 15 minutes); refresh tokens are opaque and unaffected.
    jwt_secret: SecretStr | None = None
    jwt_issuer: str = "resolveai-api"
    jwt_audience: str = "resolveai"
    access_token_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    # Refresh sessions: each rotation is valid for 7 days (sliding), but a session family never
    # outlives 30 days from the original login (approved 2026-12-02).
    refresh_token_ttl_seconds: int = Field(default=7 * 24 * 3600, ge=300)
    refresh_session_max_seconds: int = Field(default=30 * 24 * 3600, ge=300)
    # Argon2id parameters. Defaults are argon2-cffi's RFC 9106 "low memory" profile
    # (64 MiB, t=3, p=4); the minimums are OWASP's Password Storage Cheat Sheet floor
    # (19 MiB, t=2, p=1), so configuration can never weaken hashing below it.
    argon2_memory_cost_kib: int = Field(default=65536, ge=19456)
    argon2_time_cost: int = Field(default=3, ge=2)
    argon2_parallelism: int = Field(default=4, ge=1)
    # Login throttling: failures are counted per account (org slug + email) and per client IP
    # within a sliding window. Reaching the limit blocks further attempts with exponential
    # backoff (base * 2^(extra failures)), capped; blocks always expire (no permanent lockout).
    login_account_max_failures: int = Field(default=5, ge=1)
    login_ip_max_failures: int = Field(default=20, ge=1)
    login_failure_window_seconds: int = Field(default=900, ge=1)
    login_block_base_seconds: int = Field(default=30, ge=1)
    login_block_max_seconds: int = Field(default=900, ge=1)

    # ---- Auth endpoints (P2-T3) ----
    # Self-serve organisation signup (FR-1.1). D-10: on the hosted demo it is turned off and demo
    # organisations are pre-seeded; locally it is on.
    org_signup_enabled: bool = True
    # Refresh cookie "Secure" flag. None = automatic: Secure everywhere except environment=local
    # (local development over plain http://localhost).
    refresh_cookie_secure: bool | None = None
    # Comma-separated IPs/CIDRs of reverse proxies whose X-Forwarded-For may be trusted (e.g. the
    # Next.js server). Empty: the TCP peer address is the client address.
    trusted_proxies: str = ""
    # Per-client-IP request limit on the public auth endpoints (SECURITY_DESIGN.md §5).
    auth_rate_limit_per_minute: int = Field(default=10, ge=1)
    # CSV uploads per organisation per hour (P11; SECURITY_DESIGN.md §6: imports 5/hour/org).
    import_uploads_per_hour: int = Field(default=5, ge=1)

    # ---- Background jobs (P13, DEPLOYMENT_STRATEGY.md §1 "profiles") ----
    # arq: Redis queue + the worker process (full profile, local and Compose). inline: no Redis and
    # no worker; jobs run as tasks inside the API process and the scheduled sweeps run when
    # GitHub Actions calls POST /internal/cron/{job} with `cron_secret` (lite profile: free hosts
    # offer no background workers). Inline jobs are lost on a restart; the sweeps re-queue them.
    job_backend: Literal["arq", "inline"] = "arq"
    # Jobs running at once in inline mode (the API's own requests come first on a small host).
    inline_job_concurrency: int = Field(default=2, ge=1, le=16)
    # Shared secret of the cron endpoint; unset: the endpoint does not exist (404). 32+ characters.
    cron_secret: SecretStr | None = None

    # ---- Attachments (P3-T5) ----
    # Uploads on ticket creation, replies and internal notes. Turned off on the hosted demo, whose
    # disk does not survive restarts (D-07); requests with files then answer 403
    # "attachments-disabled". Stored files stay downloadable.
    attachments_enabled: bool = True
    # Where LocalDiskStorage keeps files. Never a directory a web server serves. Docker Compose
    # mounts a named volume at /data/attachments; the default suits running the API from backend/
    # (backend/uploads/ is git-ignored).
    attachments_dir: Path = Path("uploads/attachments")

    # ---- Reply assistant LLM (P7-T4, DEPLOYMENT_STRATEGY "profiles", D-05) ----
    # none: passages only (the ₹0 default and the hosted demo). ollama: a local model (Ollama runs
    # natively on the host; from Docker use http://host.docker.internal:11434). openai_compatible:
    # any /v1/chat/completions endpoint the operator configures (text then leaves the system).
    llm_provider: Literal["none", "ollama", "openai_compatible"] = "none"
    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen2.5:7b"
    llm_api_key: SecretStr | None = None
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=300)

    # ---- Email and invitations (P2-T5) ----
    # Base URL of the web app, used to build links in emails (e.g. invitation acceptance).
    public_app_url: str = "http://localhost:3000"
    # Invitations are single use and expire after 72 hours (US-M1).
    invitation_ttl_seconds: int = Field(default=72 * 3600, ge=3600, le=30 * 24 * 3600)
    # Outgoing email. No host = email disabled: the admin gets the invitation link once in the API
    # response instead (approved 2026-12-02). Locally Docker Compose points this at Mailpit.
    smtp_host: str | None = None
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = False
    smtp_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    mail_from: str = "ResolveAI <no-reply@resolveai.localhost>"

    # ---- Health checks ----
    readiness_timeout_seconds: float = 2.0
    # RFC 9457 "type" URIs resolve to the documented error catalogue (a location we control).
    problem_type_base_url: str = (
        "https://github.com/Ihtisham001/ResolveAI/blob/main/docs/API_DESIGN.md#"
    )

    @model_validator(mode="after")
    def _production_requires_database(self) -> "Settings":
        if self.environment is Environment.PRODUCTION and self.database_url is None:
            raise ValueError("RESOLVEAI_DATABASE_URL is required in production")
        return self

    @model_validator(mode="after")
    def _validate_cron_secret(self) -> "Settings":
        if self.cron_secret is not None and len(self.cron_secret.get_secret_value().encode()) < 32:
            raise ValueError(
                "RESOLVEAI_CRON_SECRET must be at least 32 bytes (openssl rand -hex 32)"
            )
        return self

    @model_validator(mode="after")
    def _validate_auth_settings(self) -> "Settings":
        if self.jwt_secret is not None and self.jwt_secret.get_secret_value().startswith(
            "change-me"
        ):
            raise ValueError(
                "RESOLVEAI_JWT_SECRET is still the .env.example placeholder; "
                "generate one with: openssl rand -hex 32"
            )
        if self.jwt_secret is not None and len(self.jwt_secret.get_secret_value().encode()) < 32:
            raise ValueError("RESOLVEAI_JWT_SECRET must be at least 32 bytes")
        if self.environment is Environment.PRODUCTION and self.jwt_secret is None:
            raise ValueError("RESOLVEAI_JWT_SECRET is required in production")
        if self.refresh_session_max_seconds < self.refresh_token_ttl_seconds:
            raise ValueError("refresh_session_max_seconds must be >= refresh_token_ttl_seconds")
        if self.login_block_max_seconds < self.login_block_base_seconds:
            raise ValueError("login_block_max_seconds must be >= login_block_base_seconds")
        if not self.public_app_url.startswith(("http://", "https://")):
            raise ValueError("RESOLVEAI_PUBLIC_APP_URL must start with http:// or https://")
        if self.environment is Environment.PRODUCTION and not self.public_app_url.startswith(
            "https://"
        ):
            raise ValueError("RESOLVEAI_PUBLIC_APP_URL must use https in production")
        try:
            _ = self.trusted_proxy_networks
        except ValueError as error:
            raise ValueError("RESOLVEAI_TRUSTED_PROXIES must be IPs or CIDRs") from error
        if self.environment is Environment.PRODUCTION and self.refresh_cookie_secure is False:
            raise ValueError("the refresh cookie must be Secure in production")
        return self

    @property
    def trusted_proxy_networks(self) -> list[IPv4Network | IPv6Network]:
        return [
            ip_network(item.strip(), strict=False)
            for item in self.trusted_proxies.split(",")
            if item.strip()
        ]

    @property
    def cookie_secure(self) -> bool:
        if self.refresh_cookie_secure is not None:
            return self.refresh_cookie_secure
        return self.environment is not Environment.LOCAL

    @property
    def app_base_url(self) -> str:
        return self.public_app_url.rstrip("/")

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
