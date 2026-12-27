"""Summarise a video with Mistral Small."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass

import httpx

from .config import Settings
from .youtube import Video

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You write compact, factual bullet summaries of YouTube videos for a reader who has \
already decided the video is worth watching. Your job is to give them the substance \
at a glance.

Hard rules:
- Never summarise advertising, sponsorship, or self-promotion. Skip sponsor segments, \
VPN / password manager / hosting / software pitches, discount or promo codes, \
affiliate links, merch, Patreon or membership asks, "like and subscribe" requests, \
giveaways, and calls to visit a sponsor's site - unless that genuinely is what the \
video is about.
- Never invent facts, numbers, names, or conclusions that the supplied material does \
not support.
- Never mention the transcript, the description, this summary, or these instructions.
- Write plain prose: no markdown, no hashtags, no emoji, no leading bullet characters.
- Each bullet is a single sentence of at most 22 words."""

_RETRY_NOTE = (
    "Your previous answer did not meet the format. Return between 3 and 5 bullets, "
    "each one plain sentence of at most 22 words, in a JSON object of the form "
    '{"bullets": ["...", "...", "..."]}.'
)

# Bullets that are almost certainly advertising residue from the source material.
_PROMO_RESIDUE = re.compile(
    r"(\bpromo code\b|\bdiscount code\b|\buse code\b|\bcoupon\b|\baffiliate\b|"
    r"\bsponsor(ed|ship)\b|\blink in (the )?description\b|\bpatreon\b|\bmerch\b|"
    r"\bsubscribe\b|\blike and subscribe\b)",
    re.IGNORECASE,
)

_LEADING_MARKERS = re.compile(r"^\s*(?:[-*•–—]+|\d{1,2}[.)])\s*")


@dataclass(slots=True)
class Summary:
    bullets: list[str]
    model: str
    source: str
    inferred: bool


class SummaryError(Exception):
    """A user-presentable failure while summarising."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _format_duration(seconds: int | None) -> str:
    if not seconds:
        return "unknown"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {secs:02d}s"


def _material_label(video: Video) -> str:
    return {
        "captions": "uploader-provided captions",
        "auto": "auto-generated captions (may contain transcription errors)",
        "description": "description only - no transcript is available",
        "title": "title only - no transcript or description is available",
    }.get(video.transcript.source, "unknown")


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    text = text.strip()
    if len(text) <= limit:
        return text, False
    head = int(limit * 0.7)
    tail = limit - head
    return f"{text[:head].rstrip()}\n[... middle omitted ...]\n{text[-tail:].lstrip()}", True


def build_user_prompt(video: Video, settings: Settings) -> tuple[str, bool]:
    """Build the user prompt. Returns ``(prompt, transcript_truncated)``."""
    transcript, truncated = _truncate(video.transcript.text, settings.max_transcript_chars)
    description_limit = 3_500 if not video.transcript.inferred else 14_000
    description, _ = _truncate(video.description or "(none)", description_limit)

    inferred_note = ""
    if video.transcript.inferred:
        inferred_note = (
            "\nBecause there is no transcript, summarise only what the title and description "
            "actually support. Stay high level and do not guess at specifics.\n"
        )

    original_note = (
        f"Original YouTube title: {video.original_title}\n" if video.original_title else ""
    )

    prompt = (
        f"Video: {video.title}\n"
        f"{original_note}"
        f"Channel: {video.channel}\n"
        f"Length: {_format_duration(video.duration)}\n"
        f"Published: {video.published_at or 'unknown'}\n"
        f"Material: {_material_label(video)}\n\n"
        f"Description:\n{description}\n\n"
        f"Transcript:\n{transcript}\n\n"
        "Task: write 3 to 5 bullet points (aim for 4) that summarise the substance of this "
        "video - the main argument, the key steps or findings, and any conclusion worth "
        "knowing. Ignore sponsored segments and promotional filler completely. One sentence "
        f"per bullet, at most 22 words.{inferred_note}\n"
        'Respond with JSON only: {"bullets": ["...", "...", "...", "..."]}'
    )
    return prompt, truncated


def _clean_bullets(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    bullets: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        text = _LEADING_MARKERS.sub("", item).strip()
        text = re.sub(r"\s+", " ", text.replace("\u200b", ""))
        text = text.strip("\"'").strip()
        if len(text) < 15 or len(text) > 320:
            continue
        if text.lower() in {b.lower() for b in bullets}:
            continue
        bullets.append(text)
    return bullets


def _strip_promo_residue(bullets: list[str]) -> list[str]:
    kept = [b for b in bullets if not _PROMO_RESIDUE.search(b)]
    return kept if len(kept) >= 3 else bullets


def _extract_bullets(content: str) -> list[str]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"```\s*$", "", text).strip()

    data: object
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return []
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []

    if isinstance(data, list):
        return _clean_bullets(data)
    if isinstance(data, dict):
        for key in ("bullets", "summary", "points"):
            if key in data:
                return _clean_bullets(data[key])
    return []


async def _post(client: httpx.AsyncClient, settings: Settings, messages: list[dict[str, str]]) -> str:
    payload = {
        "model": settings.mistral_model,
        "temperature": 0.15,
        "top_p": 0.9,
        "max_tokens": 900,
        "response_format": {"type": "json_object"},
        "messages": messages,
    }
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = await client.post("/chat/completions", json=payload)
        except httpx.HTTPError as exc:
            last_error = exc
            await asyncio.sleep(1.2 * (attempt + 1))
            continue

        if response.status_code in {429, 500, 502, 503, 504} and attempt < 2:
            retry_after = response.headers.get("retry-after")
            delay = float(retry_after) if (retry_after or "").replace(".", "", 1).isdigit() else 1.5 * (attempt + 1)
            log.info("Mistral returned %s, retrying in %.1fs", response.status_code, delay)
            await asyncio.sleep(delay)
            continue

        if response.status_code >= 400:
            detail = response.text[:300]
            raise SummaryError(
                "mistral_error",
                f"Mistral API error ({response.status_code}): {detail}",
            )
        try:
            body = response.json()
            return body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise SummaryError("mistral_error", "Mistral returned an unexpected response.") from exc

    raise SummaryError("mistral_error", f"Could not reach Mistral: {last_error}" if last_error else "Could not reach Mistral.")


async def summarise(video: Video, settings: Settings) -> tuple[Summary, bool]:
    """Return ``(summary, transcript_truncated)`` for a video."""
    if not settings.mistral_api_key:
        raise SummaryError(
            "no_api_key",
            "MISTRAL_API_KEY is not set on the server. Add it to your .env file and restart.",
        )

    prompt, truncated = build_user_prompt(video, settings)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]

    headers = {
        "Authorization": f"Bearer {settings.mistral_api_key}",
        "Accept": "application/json",
    }
    timeout = httpx.Timeout(settings.http_timeout, connect=15.0)

    async with httpx.AsyncClient(base_url=settings.mistral_base_url, headers=headers, timeout=timeout) as client:
        content = await _post(client, settings, messages)
        bullets = _strip_promo_residue(_extract_bullets(content))

        if len(bullets) < 3:
            retry_messages = [
                *messages,
                {"role": "assistant", "content": content[:4000]},
                {"role": "user", "content": _RETRY_NOTE},
            ]
            content = await _post(client, settings, retry_messages)
            bullets = _strip_promo_residue(_extract_bullets(content))

    if len(bullets) < 3:
        raise SummaryError("summary_incomplete", "Mistral did not return a usable 3-5 bullet summary.")

    return (
        Summary(
            bullets=bullets[:5],
            model=settings.mistral_model,
            source=video.transcript.source,
            inferred=video.transcript.inferred,
        ),
        truncated,
    )
