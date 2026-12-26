"""Caption track selection and parsing.

YouTube serves captions in several formats. We always prefer ``json3`` because it
has the least duplicated text, then fall back to VTT and finally the legacy
``srv1`` XML format.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any, Iterable, Iterator

PREFERRED_EXTS = ("json3", "vtt", "srv1", "ttml")

_ENGLISH_PREFERENCE = ("en", "en-US", "en-GB", "en-orig")

_TAG_RE = re.compile(r"<[^>]+>")
_TS_LINE_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}\s*-->")
_CUE_ID_RE = re.compile(r"^(?:cue-)?\d+$", re.IGNORECASE)
_VTT_META_RE = re.compile(
    r"^(WEBVTT|Kind:|Language:|NOTE\b|STYLE\b|REGION\b|X-TIMESTAMP-MAP)"
)
_SRV_TEXT_RE = re.compile(r"<text\b[^>]*>(.*?)</text>", re.DOTALL | re.IGNORECASE)
_TTML_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.DOTALL | re.IGNORECASE)

# Captions that carry no semantic content.
_NOISE_LINES = {
    "[music]",
    "[applause]",
    "[laughter]",
    "music",
    "applause",
    "laughter",
    "[silence]",
    "foreign",
    "[foreign]",
}


def _sorted_track_keys(tracks: dict[str, Any]) -> list[str]:
    """English tracks first (exact match before regional variants), then the rest."""
    keys = list(tracks.keys())
    ordered: list[str] = []

    for want in _ENGLISH_PREFERENCE:
        if want in tracks:
            ordered.append(want)

    ordered.extend(
        key
        for key in sorted(keys)
        if key not in ordered and key.lower().startswith("en")
    )
    ordered.extend(key for key in sorted(keys) if key not in ordered)
    return ordered


def _formats_for_track(track: Any) -> list[tuple[str, str]]:
    """Return (ext, url) pairs for one track, best format first."""
    if not isinstance(track, list):
        return []

    by_ext: dict[str, str] = {}
    for entry in track:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        ext = (entry.get("ext") or "").lower()
        if url and ext and ext not in by_ext:
            by_ext[ext] = url

    ordered: list[tuple[str, str]] = []
    for ext in PREFERRED_EXTS:
        if ext in by_ext:
            ordered.append((ext, by_ext[ext]))
    ordered.extend((ext, url) for ext, url in by_ext.items() if ext not in PREFERRED_EXTS)
    return ordered


def iter_caption_candidates(info: dict[str, Any], limit: int = 8) -> Iterator[tuple[str, str, str, str]]:
    """Yield ``(source, lang, ext, url)`` caption candidates, best first.

    ``source`` is ``"captions"`` for uploader-provided subtitles and ``"auto"``
    for YouTube's automatic captions.
    """
    seen: set[tuple[str, str]] = set()
    emitted = 0

    for source, field in (("captions", "subtitles"), ("auto", "automatic_captions")):
        tracks = info.get(field) or {}
        if not isinstance(tracks, dict):
            continue
        for lang in _sorted_track_keys(tracks):
            if emitted >= limit:
                return
            for ext, url in _formats_for_track(tracks[lang]):
                if emitted >= limit:
                    return
                key = (source, url)
                if key in seen:
                    continue
                seen.add(key)
                emitted += 1
                yield source, lang, ext, url


def pick_caption_language(info: dict[str, Any]) -> str | None:
    for source, lang, _ext, _url in iter_caption_candidates(info, limit=1):
        return f"{lang} ({'manual' if source == 'captions' else 'auto'})"
    return None


def _collapse_whitespace(text: str) -> str:
    return " ".join(text.replace("\u200b", "").split())


def _dedupe_rolling(lines: Iterable[str]) -> list[str]:
    """Drop the duplicated, progressively longer cues that auto captions emit."""
    out: list[str] = []
    for raw in lines:
        line = _collapse_whitespace(raw)
        if not line:
            continue
        if line.lower() in _NOISE_LINES:
            continue
        if out:
            previous = out[-1]
            if line == previous:
                continue
            # "the cat" -> "the cat sat" (rolling cue grows)
            if line.startswith(previous) and len(line) - len(previous) <= 60:
                out[-1] = line
                continue
            # "the cat sat" -> "the cat" (rolling cue repeats a prefix)
            if previous.startswith(line) and len(previous) - len(line) <= 60:
                continue
        out.append(line)
    return out


def _parse_json3(payload: str) -> list[str]:
    data = json.loads(payload)
    lines: list[str] = []
    for event in data.get("events") or []:
        if not isinstance(event, dict):
            continue
        segs = event.get("segs")
        if isinstance(segs, list):
            text = "".join(str(seg.get("utf8", "")) for seg in segs if isinstance(seg, dict))
        else:
            text = str(event.get("utf8") or "")
        text = text.replace("\n", " ").strip()
        if text:
            lines.append(text)
    return lines


def _parse_vtt(payload: str) -> list[str]:
    lines: list[str] = []
    for raw in payload.splitlines():
        line = raw.strip()
        if not line or _TS_LINE_RE.match(line) or _VTT_META_RE.match(line):
            continue
        if _CUE_ID_RE.match(line):
            continue
        if "-->" in line:
            continue
        line = _TAG_RE.sub("", line)
        line = html.unescape(line)
        if line.strip():
            lines.append(line)
    return lines


def _parse_srv1(payload: str) -> list[str]:
    chunks = [_TAG_RE.sub("", chunk) for chunk in _SRV_TEXT_RE.findall(payload)]
    if not chunks:
        return []
    text = " ".join(html.unescape(chunk) for chunk in chunks if chunk.strip())
    return [text]


def _parse_ttml(payload: str) -> list[str]:
    chunks = [_TAG_RE.sub("", chunk) for chunk in _TTML_P_RE.findall(payload)]
    return [html.unescape(chunk) for chunk in chunks if chunk.strip()]


def parse_captions(payload: str, ext: str) -> str:
    """Convert a raw caption payload into a single readable transcript string."""
    ext = (ext or "").lower()
    parsers = {
        "json3": _parse_json3,
        "vtt": _parse_vtt,
        "srv1": _parse_srv1,
        "ttml": _parse_ttml,
    }
    parser = parsers.get(ext)
    if parser is None:
        return ""

    try:
        lines = parser(payload)
    except (ValueError, TypeError):
        return ""

    cleaned = _dedupe_rolling(lines)
    text = _collapse_whitespace(" ".join(cleaned))
    # Remove spaces that VTT tagging can leave before punctuation.
    return re.sub(r"\s+([,.!?;:])", r"\1", text).strip()
