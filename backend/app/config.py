from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"

    # Database & cache
    database_path: str = str(REPO_ROOT / "data" / "ticketcompare.db")
    event_search_cache_ttl_sec: int = 600  # 10 min
    team_directory_cache_ttl_sec: int = 86400  # 24 h
    price_cache_ttl_sec: int = 90  # 90 sec
    sitemap_cache_ttl_sec: int = 43200  # 12 h
    mapping_cache_ttl_sec: int = 86400  # 24 h

    # HTTP behavior
    user_agent: str = "TicketCompare/0.1 (local sports ticket comparison app)"
    request_timeout_sec: float = 12.0
    max_concurrent_providers: int = 11
    provider_rate_limit_per_sec: float = 2.0

    # Optional official API credentials (never required to boot)
    seatgeek_client_id: str | None = None
    seatgeek_client_secret: str | None = None
    ticketmaster_api_key: str | None = None
    stubhub_client_id: str | None = None
    stubhub_client_secret: str | None = None
    viagogo_client_id: str | None = None
    viagogo_client_secret: str | None = None

    # Optional CORS origins for Vite dev server
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]


settings = Settings()
