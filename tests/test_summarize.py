import json

import pytest

from app import summarize as summarize_module
from app.config import Settings
from app.summarize import (
    SummaryError,
    _clean_bullets,
    _strip_promo_residue,
    build_user_prompt,
    summarise,
)
from app.youtube import Transcript, Video


def make_settings(**overrides) -> Settings:
    base = dict(
        mistral_api_key="test-key",
        mistral_model="mistral-small-latest",
        mistral_base_url="https://api.mistral.ai/v1",
        max_transcript_chars=1000,
        http_timeout=10,
        max_parallel=1,
        auth_user=None,
        auth_password=None,
        cookies_file=None,
        proxy=None,
    )
    base.update(overrides)
    return Settings(**base)


def make_video(source="auto", text="The video explains how a heat pump works.", description="A description.") -> Video:
    return Video(
        id="aaaaaaaaaaa",
        title="Heat pumps explained",
        channel="Test Channel",
        channel_url=None,
        duration=3725,
        thumbnail="https://i.ytimg.com/vi/aaaaaaaaaaa/hqdefault.jpg",
        url="https://www.youtube.com/watch?v=aaaaaaaaaaa",
        published_at="2026-01-02",
        description=description,
        transcript=Transcript(text=text, source=source, language="en", inferred=source != "auto"),
    )


def test_prompt_includes_material_and_no_sponsor_rule():
    prompt, truncated = build_user_prompt(make_video(), make_settings())
    assert not truncated
    assert "Material: auto-generated captions" in prompt
    assert "Heat pumps explained" in prompt
    assert "Ignore sponsored segments and promotional filler completely." in prompt
    assert "There is no transcript" not in prompt


def test_prompt_includes_original_title_when_dearrow_renamed_it():
    video = make_video()
    video.title = "Crowd sourced title"
    video.original_title = "CLICKBAIT!!! (you won't believe this)"
    video.title_source = "dearrow"

    prompt, _ = build_user_prompt(video, make_settings())
    assert "Video: Crowd sourced title" in prompt
    assert "Original YouTube title: CLICKBAIT!!! (you won't believe this)" in prompt


def test_prompt_flags_inferred_material():
    video = make_video(source="description", text="A short description of a video about pumps.")
    prompt, _ = build_user_prompt(video, make_settings())
    assert "Material: description only" in prompt
    assert "Because there is no transcript" in prompt


def test_prompt_truncates_long_transcripts_in_the_middle():
    video = make_video(text="A" * 5000)
    prompt, truncated = build_user_prompt(video, make_settings(max_transcript_chars=1000))
    assert truncated is True
    assert "[... middle omitted ...]" in prompt
    assert len(prompt) < 5000


def test_clean_bullets_strips_markers_and_drops_junk():
    raw = [
        "- The first real bullet point here.",
        "2. A numbered bullet point here.",
        "short",
        "",
        "The first real bullet point here.",
        "• A third bullet that survived the filter.",
    ]
    cleaned = _clean_bullets(raw)
    assert cleaned == [
        "The first real bullet point here.",
        "A numbered bullet point here.",
        "A third bullet that survived the filter.",
    ]


def test_promo_residue_is_removed_when_enough_bullets_remain():
    bullets = [
        "The host compares two bench designs in detail.",
        "A moisture reading is taken after one week.",
        "Use code SAVE10 for 10% off your first order.",
        "The recommended finish is oil rather than varnish.",
    ]
    kept = _strip_promo_residue(bullets)
    assert len(kept) == 3
    assert all("SAVE10" not in bullet for bullet in kept)


def test_promo_filter_keeps_bullets_when_it_would_break_the_minimum():
    bullets = [
        "A coupon code is offered for the sponsor's meal kit.",
        "Sponsor links are listed below the video.",
        "Two recipes are compared side by side.",
    ]
    assert _strip_promo_residue(bullets) == bullets


async def test_summarise_requires_api_key():
    with pytest.raises(SummaryError) as excinfo:
        await summarise(make_video(), make_settings(mistral_api_key=""))
    assert excinfo.value.code == "no_api_key"


async def test_summarise_retries_when_too_few_bullets(monkeypatch):
    calls = []

    async def fake_post(_client, _settings, messages):
        calls.append(messages[-1]["content"])
        if len(calls) == 1:
            return json.dumps({"bullets": ["Only one bullet, which is not enough."]})
        return json.dumps(
            {
                "bullets": [
                    "The video explains how a heat pump moves heat rather than making it.",
                    "It compares installation costs and running costs over a year.",
                    "It closes with maintenance advice for cold climates.",
                    "It notes that insulation matters as much as the unit itself.",
                ]
            }
        )

    monkeypatch.setattr(summarize_module, "_post", fake_post)
    summary, truncated = await summarise(make_video(), make_settings())
    assert len(summary.bullets) == 4
    assert summary.inferred is False
    assert truncated is False
    assert "between 3 and 5 bullets" in calls[1]


async def test_summarise_fails_clearly_when_model_will_not_cooperate(monkeypatch):
    async def fake_post(_client, _settings, _messages):
        return json.dumps({"bullets": []})

    monkeypatch.setattr(summarize_module, "_post", fake_post)
    with pytest.raises(SummaryError) as excinfo:
        await summarise(make_video(), make_settings())
    assert excinfo.value.code == "summary_incomplete"
