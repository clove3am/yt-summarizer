"""Fetch video metadata and transcripts with yt-dlp."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx
import yt_dlp

from .captions import iter_caption_candidates, parse_captions
from .config import Settings

log = logging.getLogger(__name__)

YTDLP_VERSION = getattr(yt_dlp.version, "__version__", "unknown")

WATCH_URL = "https://www.youtube.com/watch?v={id}"
THUMBNAIL_FALLBACK = "https://i.ytimg.com/vi/{id}/hqdefault.jpg"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_UNAVAILABLE_MARKERS = (
    "private video",
    "video unavailable",
    "video is unavailable",
    "this video is not available",
    "members-only",
    "has been removed",
    "terminated",
    "incomplete youtube id",
)
_GEO_MARKERS = (
    "not made this video available in your country",
    "blocked it in your country",
    "geo restricted",
)
_BOT_MARKERS = (
    "sign in to confirm you're not a bot",
    "confirm your age",
    "age-restricted",
)
_FORMAT_ERROR_MARKERS = (
    "requested format is not available",
    "no video formats found",
    "no formats found",
)
# Client order used only when YouTube refuses to hand out formats to the default client.
_FORMAT_RETRY_CLIENTS = ("web_embedded", "android", "ios")


class VideoError(Exception):
    """A user-presentable failure while resolving a video."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(slots=True)
class Transcript:
    text: str
    source: str  # "captions" | "auto" | "description" | "title"
    language: str | None = None
    inferred: bool = False

    @property
    def chars(self) -> int:
        return len(self.text)


@dataclass(slots=True)
class Video:
    id: str
    title: str
    channel: str
    channel_url: str | None
    duration: int | None
    thumbnail: str
    url: str
    published_at: str | None
    description: str
    transcript: Transcript
    view_count: int | None = None
    # Filled in by DeArrow when the community has better titles/thumbnails.
    title_source: str = "youtube"
    original_title: str | None = None
    title_votes: int = 0
    thumbnail_source: str = "youtube"
    thumbnail_votes: int = 0


class _CollectingLogger:
    """Minimal yt-dlp logger that keeps messages for error reporting."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        self.messages.append(msg)

    def error(self, msg: str) -> None:
        self.messages.append(msg)


def _player_opts(settings: Settings, player_client: str | None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "skip_download": True,
        "noplaylist": True,
        "no_color": True,
        "socket_timeout": 20,
        "retries": 2,
        "extractor_retries": 1,
        # Metadata + subtitles only: videos with no playable formats (DRM, live,
        # region locks) must still resolve instead of raising a format error.
        "ignore_no_formats_error": True,
    }
    if settings.cookies_file:
        opts["cookiefile"] = settings.cookies_file
    if settings.proxy:
        opts["proxy"] = settings.proxy
    if player_client:
        opts["extractor_args"] = {"youtube": {"player_client": [player_client]}}
    return opts


def _ensure_real_info(info: dict[str, Any], video_id: str) -> None:
    """Reject the placeholder metadata yt-dlp invents for unavailable videos.

    yt-dlp normally raises for a missing video. With ``ignore_no_formats_error``
    it can instead return an info dict whose title is ``"<extractor> video #<id>"``;
    summarising that would invent content, so treat it as unavailable.
    """
    title = str(info.get("title") or "").strip()
    if not title:
        return
    placeholder = re.fullmatch(
        rf"[\w.:-]+\s+video\s+#{re.escape(video_id)}", title, flags=re.IGNORECASE
    )
    if placeholder:
        raise VideoError("unavailable", "This video is unavailable, private, or removed.")


def _extract_info(video_id: str, settings: Settings, player_client: str | None = None) -> dict[str, Any]:
    opts = _player_opts(settings, player_client)
    logger = _CollectingLogger()
    opts["logger"] = logger
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(WATCH_URL.format(id=video_id), download=False)
    except yt_dlp.utils.DownloadError as exc:
        message = str(exc).replace("ERROR: ", "").strip()
        # Drop yt-dlp's "[youtube] <id>: " prefix so the UI shows plain language.
        message = re.sub(r"^\[[a-z0-9_:.-]+\]\s*[A-Za-z0-9_-]{11}:\s*", "", message, flags=re.IGNORECASE)
        lowered = message.lower()
        if any(marker in lowered for marker in _GEO_MARKERS):
            raise VideoError(
                "unavailable", "This video is not available in the server's region."
            ) from exc
        if any(marker in lowered for marker in _BOT_MARKERS):
            raise VideoError(
                "bot_check",
                "YouTube asked for a sign-in check. Try again later, or mount a "
                "cookies.txt and set YTDLP_COOKIES_FILE.",
            ) from exc
        if any(marker in lowered for marker in _UNAVAILABLE_MARKERS):
            raise VideoError("unavailable", "This video is unavailable, private, or removed.") from exc
        raise VideoError(
            "ytdlp_error", f"Could not read the video from YouTube: {message[:280]}"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - yt-dlp raises many error types
        raise VideoError(
            "ytdlp_error", f"Could not read the video from YouTube: {str(exc)[:280]}"
        ) from exc

    if not isinstance(info, dict):
        raise VideoError("ytdlp_error", "YouTube returned no metadata for this video.")
    if info.get("entries"):
        entries = [entry for entry in info["entries"] if entry]
        if not entries:
            raise VideoError("unavailable", "This video is unavailable.")
        info = entries[0]
    _ensure_real_info(info, video_id)
    return info


def _with_fmt(url: str, ext: str) -> str:
    if ext in {"json3", "srv1", "ttml"} and "fmt=" not in url:
        return f"{url}{'&' if '?' in url else '?'}fmt={ext}"
    return url


def _caption_text(
    info: dict[str, Any],
    *,
    timeout: float = 15.0,
) -> tuple[str, str, str] | None:
    """Return ``(text, source, language)`` for the best usable caption track."""
    candidates = list(iter_caption_candidates(info, limit=6))
    if not candidates:
        return None

    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.youtube.com/",
    }
    try:
        client = httpx.Client(timeout=timeout, follow_redirects=True, headers=headers)
    except Exception:  # noqa: BLE001 - defensive; client creation should not fail
        return None

    with client:
        for source, lang, ext, url in candidates:
            try:
                response = client.get(_with_fmt(url, ext))
            except httpx.HTTPError as exc:
                log.debug("caption fetch failed (%s/%s): %s", lang, ext, exc)
                continue
            if response.status_code == 429:
                log.info("caption endpoint rate-limited for %s", lang)
                continue
            if response.status_code != 200 or not response.text.strip():
                continue
            text = parse_captions(response.text, ext)
            if len(text) >= 80:
                return text, ("captions" if source == "captions" else "auto"), lang
    return None


def _clean_description(description: str) -> str:
    lines = [line.rstrip() for line in (description or "").replace("\r\n", "\n").split("\n")]
    collapsed: list[str] = []
    for line in lines:
        if not line and collapsed and not collapsed[-1]:
            continue
        collapsed.append(line)
    return "\n".join(collapsed).strip()


def _normalise_date(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = str(raw)
    for fmt, value in (("%Y%m%d", raw[:8]), ("%Y-%m-%d", raw[:10])):
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _clean_title(title: str) -> str:
    return re.sub(r"\s+", " ", (title or "").replace("\u200b", " ")).strip()


def fetch_video(video_id: str, settings: Settings) -> Video:
    """Resolve a watch-later video into metadata plus a transcript.

    Caption downloads are retried once with a different YouTube player client,
    because the timedtext endpoint can rate-limit individual clients. If no
    captions can be obtained, the description is used and flagged as inferred.
    """
    try:
        info = _extract_info(video_id, settings)
    except VideoError as exc:
        if not any(marker in exc.message.lower() for marker in _FORMAT_ERROR_MARKERS):
            raise
        # Some videos only expose formats to certain player clients. Retry before
        # giving up so a format-selection quirk does not lose the whole video.
        info = None
        last_error: VideoError = exc
        for client in _FORMAT_RETRY_CLIENTS:
            try:
                info = _extract_info(video_id, settings, player_client=client)
                log.info("recovered %s using player client %s", video_id, client)
                break
            except VideoError as retry_exc:
                last_error = retry_exc
        if info is None:
            raise VideoError(
                "unavailable",
                "YouTube would not provide this video's formats (it may be DRM-protected or region-locked).",
            ) from last_error

    title = _clean_title(str(info.get("title") or info.get("fulltitle") or "Untitled video"))
    description = _clean_description(str(info.get("description") or ""))
    channel = str(info.get("channel") or info.get("uploader") or "").strip()
    if channel.upper() in {"NA", "N/A"}:
        channel = ""
    channel = channel or "Unknown channel"
    channel_url = info.get("channel_url") or info.get("uploader_url")
    duration = info.get("duration")
    if isinstance(duration, float):
        duration = int(round(duration))
    thumbnail = info.get("thumbnail") or THUMBNAIL_FALLBACK.format(id=video_id)

    caption = _caption_text(info)
    if caption is None:
        try:
            retry_info = _extract_info(video_id, settings, player_client="android")
            caption = _caption_text(retry_info)
        except Exception:  # noqa: BLE001 - the retry is best-effort
            caption = None

    if caption:
        text, source, language = caption
        transcript = Transcript(text=text, source=source, language=language, inferred=False)
    elif description:
        transcript = Transcript(
            text=description,
            source="description",
            language=info.get("language"),
            inferred=True,
        )
    else:
        transcript = Transcript(text=title, source="title", language=None, inferred=True)

    return Video(
        id=str(info.get("id") or video_id),
        title=title,
        channel=channel,
        channel_url=channel_url,
        duration=duration if isinstance(duration, int) else None,
        thumbnail=str(thumbnail),
        url=WATCH_URL.format(id=video_id),
        published_at=_normalise_date(info.get("upload_date")),
        description=description,
        transcript=transcript,
        view_count=info.get("view_count"),
    )


def version_string() -> str:
    return YTDLP_VERSION


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
