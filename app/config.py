"""Runtime configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MODEL = "mistral-small-latest"
DEFAULT_MISTRAL_BASE = "https://api.mistral.ai/v1"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    mistral_api_key: str
    mistral_model: str
    mistral_base_url: str
    max_transcript_chars: int
    http_timeout: int
    max_parallel: int
    auth_user: str | None
    auth_password: str | None
    cookies_file: str | None
    proxy: str | None
    ytdlp_stagger_min: float = 1.0
    ytdlp_stagger_max: float = 10.0
    dearrow_enabled: bool = True
    dearrow_titles: bool = True
    dearrow_thumbnails: bool = False
    dearrow_base_url: str = "https://sponsor.ajay.app"
    dearrow_timeout: float = 5.0
    dearrow_min_votes: int = 1
    log_level: str = "info"
    port: int = 8080

    @property
    def auth_enabled(self) -> bool:
        return bool(self.auth_user and self.auth_password)


def load_settings() -> Settings:
    cookies = os.environ.get("YTDLP_COOKIES_FILE", "").strip() or None
    if cookies and not Path(cookies).is_file():
        # Fail soft: an unreadable cookie file should not stop the app from booting.
        cookies = None

    stagger_min = min(120.0, max(0.0, _env_float("YTDLP_STAGGER_MIN", 1.0)))
    stagger_max = min(300.0, max(0.0, _env_float("YTDLP_STAGGER_MAX", 10.0)))
    if stagger_max < stagger_min:
        stagger_min, stagger_max = stagger_max, stagger_min

    return Settings(
        mistral_api_key=os.environ.get("MISTRAL_API_KEY", "").strip(),
        mistral_model=os.environ.get("MISTRAL_MODEL", "").strip() or DEFAULT_MODEL,
        mistral_base_url=(os.environ.get("MISTRAL_API_BASE", "").strip() or DEFAULT_MISTRAL_BASE).rstrip("/"),
        max_transcript_chars=max(2000, _env_int("MAX_TRANSCRIPT_CHARS", 90_000)),
        http_timeout=max(5, _env_int("HTTP_TIMEOUT", 45)),
        max_parallel=max(1, _env_int("MAX_PARALLEL", 3)),
        auth_user=os.environ.get("APP_USERNAME", "").strip() or None,
        auth_password=os.environ.get("APP_PASSWORD", "").strip() or None,
        cookies_file=cookies,
        proxy=os.environ.get("YTDLP_PROXY", "").strip() or None,
        ytdlp_stagger_min=stagger_min,
        ytdlp_stagger_max=stagger_max,
        dearrow_enabled=_env_bool("DEARROW_ENABLED", True),
        dearrow_titles=_env_bool("DEARROW_TITLES", True),
        dearrow_thumbnails=_env_bool("DEARROW_THUMBNAILS", False),
        dearrow_base_url=(os.environ.get("DEARROW_BASE_URL", "").strip() or "https://sponsor.ajay.app").rstrip("/"),
        dearrow_timeout=min(20.0, max(1.0, _env_float("DEARROW_TIMEOUT", 5.0))),
        dearrow_min_votes=min(100, max(0, _env_int("DEARROW_MIN_VOTES", 1))),
        log_level=os.environ.get("LOG_LEVEL", "info").strip() or "info",
        port=_env_int("PORT", 8080),
    )


settings = load_settings()
