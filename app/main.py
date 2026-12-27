"""FastAPI app: summarise a YouTube video and serve the web UI."""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import settings
from .dearrow import apply_branding, fetch_branding
from .stagger import StaggerGate
from .summarize import SummaryError, summarise
from .youtube import VideoError, fetch_video, now_iso, version_string

log = logging.getLogger("yt_summarizer")

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

_ytdlp_sem = asyncio.Semaphore(settings.max_parallel)
_llm_sem = asyncio.Semaphore(max(2, settings.max_parallel))
_stagger = StaggerGate(settings.ytdlp_stagger_min, settings.ytdlp_stagger_max)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log.info(
        "yt-summarizer ready | model=%s | yt-dlp=%s | auth=%s | stagger=%s-%ss",
        settings.mistral_model,
        version_string(),
        "on" if settings.auth_enabled else "off",
        _stagger.bounds[0],
        _stagger.bounds[1],
    )
    if not settings.mistral_api_key:
        log.warning("MISTRAL_API_KEY is not set - summaries will fail until it is configured")
    log.info(
        "DeArrow %s%s",
        "on" if settings.dearrow_enabled else "off",
        f" ({settings.dearrow_base_url})" if settings.dearrow_enabled else "",
    )
    yield


app = FastAPI(
    title="YouTube Watch Later Digest",
    version="1.5.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


class SummarizeRequest(BaseModel):
    id: str = Field(min_length=1, max_length=64)


def _error(status: int, video_id: str, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"ok": False, "id": video_id, "code": code, "error": message},
    )


@app.middleware("http")
async def auth_and_headers(request: Request, call_next):
    path = request.url.path

    if settings.auth_enabled and path != "/api/health":
        header = request.headers.get("authorization", "")
        authorised = False
        if header.lower().startswith("basic "):
            try:
                decoded = base64.b64decode(header[6:].strip()).decode("utf-8")
                username, _, password = decoded.partition(":")
                authorised = secrets.compare_digest(
                    username, settings.auth_user or ""
                ) and secrets.compare_digest(password, settings.auth_password or "")
            except (ValueError, UnicodeDecodeError):
                authorised = False
        if not authorised:
            return PlainTextResponse(
                "Authentication required.\n",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="yt-summarizer", charset="UTF-8"'},
            )

    response: Response = await call_next(request)

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'self'",
    )
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health")
async def health() -> dict:
    return {
        "ok": True,
        "model": settings.mistral_model,
        "ytdlp": version_string(),
        "mistralConfigured": bool(settings.mistral_api_key),
        "authEnabled": settings.auth_enabled,
        "ytdlpStagger": {
            "min": settings.ytdlp_stagger_min,
            "max": settings.ytdlp_stagger_max,
        },
        "dearrowEnabled": settings.dearrow_enabled,
        "dearrowTitles": settings.dearrow_titles,
        "dearrowThumbnails": settings.dearrow_thumbnails,
    }


@app.post("/api/summarize")
async def summarize_endpoint(payload: SummarizeRequest):
    video_id = payload.id.strip()
    if not VIDEO_ID_RE.match(video_id):
        return _error(400, video_id, "bad_id", "That does not look like a YouTube video ID.")

    started = time.perf_counter()

    try:
        # Space out YouTube lookups by a random delay (1-10s by default) so a
        # pasted list does not hammer the extractor in one burst.
        stagger_waited = await _stagger.wait()
        async with _ytdlp_sem:
            video = await asyncio.to_thread(fetch_video, video_id, settings)
        try:
            branding = await fetch_branding(video_id, settings)
        except Exception:  # noqa: BLE001 - DeArrow must never break a summary
            log.exception("DeArrow lookup crashed for %s", video_id)
            branding = None
        video = apply_branding(video, branding)
    except VideoError as exc:
        log.info("video %s failed: %s (%s)", video_id, exc.message, exc.code)
        status = 422 if exc.code in {"unavailable", "bad_id"} else 502
        return _error(status, video_id, exc.code, exc.message)
    except Exception as exc:  # noqa: BLE001 - never leak a traceback to the client
        log.exception("unexpected error resolving %s", video_id)
        return _error(500, video_id, "internal", f"Unexpected error while reading the video: {exc}")

    try:
        async with _llm_sem:
            summary, truncated = await summarise(video, settings)
    except SummaryError as exc:
        log.info("summary for %s failed: %s (%s)", video_id, exc.message, exc.code)
        status = 503 if exc.code == "no_api_key" else 502
        return _error(status, video_id, exc.code, exc.message)
    except Exception as exc:  # noqa: BLE001
        log.exception("unexpected error summarising %s", video_id)
        return _error(500, video_id, "internal", f"Unexpected error while summarising: {exc}")

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    log.info(
        "summarised %s in %sms (source=%s, title=%s, thumbnail=%s, transcript_chars=%s, truncated=%s)",
        video_id,
        elapsed_ms,
        summary.source,
        video.title_source,
        video.thumbnail_source,
        video.transcript.chars,
        truncated,
    )
    if stagger_waited >= 0.05:
        log.debug("staggered %s by %.1fs", video_id, stagger_waited)

    return {
        "ok": True,
        "id": video.id,
        "elapsedMs": elapsed_ms,
        "staggerMs": int(stagger_waited * 1000),
        "video": {
            "id": video.id,
            "title": video.title,
            "originalTitle": video.original_title,
            "titleSource": video.title_source,
            "titleVotes": video.title_votes,
            "channel": video.channel,
            "channelUrl": video.channel_url,
            "duration": video.duration,
            "thumbnail": video.thumbnail,
            "thumbnailSource": video.thumbnail_source,
            "url": video.url,
            "publishedAt": video.published_at,
            "viewCount": video.view_count,
            "summary": {
                "bullets": summary.bullets,
                "source": summary.source,
                "inferred": summary.inferred,
                "transcriptChars": video.transcript.chars,
                "truncated": truncated,
            },
            "model": summary.model,
            "generatedAt": now_iso(),
        },
    }


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
else:  # pragma: no cover - only hit in a broken deployment
    @app.get("/")
    async def missing_ui() -> JSONResponse:
        return JSONResponse({"error": "web/ directory not found"}, status_code=500)
