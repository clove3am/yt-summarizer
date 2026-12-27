"""DeArrow crowd-sourced titles and thumbnails.

DeArrow (https://dearrow.ajay.app) lets viewers replace clickbait titles and
thumbnails. Its API is optional here: any failure just means the original
YouTube metadata is kept.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from .config import Settings
from .youtube import THUMBNAIL_FALLBACK, Video

log = logging.getLogger(__name__)

THUMBNAIL_ENDPOINT = "https://dearrow-thumb.ajay.app/api/v1/getThumbnail"
USER_AGENT = "yt-summarizer/1.4 (+https://github.com/clove3am/yt-summarizer)"

# DeArrow prefixes words with ">" to stop auto-titlers changing their case.
_TITLE_MARKER_RE = re.compile(r"(?<!\S)>(?=\S)")


@dataclass(slots=True)
class Branding:
    title: str | None = None
    title_votes: int = 0
    title_locked: bool = False
    thumbnail_time: float | None = None
    thumbnail_votes: int = 0
    thumbnail_locked: bool = False

    @property
    def has_title(self) -> bool:
        return bool(self.title)

    @property
    def has_thumbnail(self) -> bool:
        return self.thumbnail_time is not None


def clean_title(title: str) -> str:
    """Drop DeArrow's formatting markers and normalise whitespace."""
    cleaned = _TITLE_MARKER_RE.sub("", title or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _best_entry(entries: Any, min_votes: int) -> dict[str, Any] | None:
    """Pick the submission DeArrow clients would show.

    The service returns locked submissions first and then by votes; reproduce
    that by ranking on (locked, votes). Entries marked ``original`` mean the
    community prefers the original, so the caller keeps YouTube's value.
    """
    if not isinstance(entries, list):
        return None
    candidates = [entry for entry in entries if isinstance(entry, dict)]
    if not candidates:
        return None

    best = max(candidates, key=lambda entry: (bool(entry.get("locked")), _as_int(entry.get("votes"))))
    votes = _as_int(best.get("votes"))
    if not bool(best.get("locked")) and votes < max(0, min_votes):
        return None
    if bool(best.get("original")):
        return None
    return best


def parse_branding(
    payload: Any,
    min_votes: int = 1,
    *,
    titles: bool = True,
    thumbnails: bool = True,
) -> Branding | None:
    if not isinstance(payload, dict):
        return None

    branding = Branding()

    best_title = _best_entry(payload.get("titles"), min_votes) if titles else None
    if best_title:
        title = clean_title(str(best_title.get("title") or ""))[:300]
        if title:
            branding.title = title
            branding.title_votes = _as_int(best_title.get("votes"))
            branding.title_locked = bool(best_title.get("locked"))

    best_thumbnail = _best_entry(payload.get("thumbnails"), min_votes) if thumbnails else None
    if best_thumbnail:
        timestamp = best_thumbnail.get("timestamp")
        if isinstance(timestamp, (int, float)) and timestamp >= 0:
            branding.thumbnail_time = float(timestamp)
            branding.thumbnail_votes = _as_int(best_thumbnail.get("votes"))
            branding.thumbnail_locked = bool(best_thumbnail.get("locked"))

    return branding if (branding.has_title or branding.has_thumbnail) else None


def thumbnail_url(video_id: str, timestamp: float) -> str:
    """URL for a DeArrow thumbnail frame, falling back to the YouTube poster."""
    query = urlencode(
        {
            "videoID": video_id,
            "time": f"{timestamp:.3f}",
            # A 307 redirect sends the browser to the original poster if the
            # frame cannot be generated, so a card never ends up broken.
            "redirectUrl": THUMBNAIL_FALLBACK.format(id=video_id),
        }
    )
    return f"{THUMBNAIL_ENDPOINT}?{query}"


async def fetch_branding(
    video_id: str,
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Branding | None:
    """Fetch DeArrow submissions. Never raises: ``None`` means "no data"."""
    if not settings.dearrow_enabled:
        return None
    if not settings.dearrow_titles and not settings.dearrow_thumbnails:
        return None

    url = f"{settings.dearrow_base_url.rstrip('/')}/api/branding"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    try:
        async with httpx.AsyncClient(
            timeout=settings.dearrow_timeout, headers=headers, transport=transport
        ) as client:
            response = await client.get(url, params={"videoID": video_id})
    except httpx.HTTPError as exc:
        log.info("DeArrow lookup failed for %s: %s", video_id, exc)
        return None

    if response.status_code == 404:
        return None
    if response.status_code != 200:
        log.info("DeArrow returned %s for %s", response.status_code, video_id)
        return None
    try:
        payload = response.json()
    except ValueError:
        log.info("DeArrow returned invalid JSON for %s", video_id)
        return None

    return parse_branding(
        payload,
        settings.dearrow_min_votes,
        titles=settings.dearrow_titles,
        thumbnails=settings.dearrow_thumbnails,
    )


def apply_branding(video: Video, branding: Branding | None) -> Video:
    """Overlay DeArrow's title/thumbnail onto a video, keeping the originals."""
    if branding is None:
        return video

    if branding.title and branding.title.casefold() != video.title.casefold():
        video.original_title = video.title
        video.title = branding.title
        video.title_source = "dearrow"
        video.title_votes = branding.title_votes

    if branding.thumbnail_time is not None:
        video.thumbnail = thumbnail_url(video.id, branding.thumbnail_time)
        video.thumbnail_source = "dearrow"
        video.thumbnail_votes = branding.thumbnail_votes

    return video
