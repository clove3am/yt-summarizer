import httpx
import pytest

from app import dearrow
from app.config import Settings
from app.dearrow import Branding, apply_branding, clean_title, fetch_branding, parse_branding, thumbnail_url
from app.youtube import Transcript, Video

VIDEO_ID = "dQw4w9WgXcQ"


def make_settings(**overrides) -> Settings:
    base = dict(
        mistral_api_key="test-key",
        mistral_model="mistral-small-latest",
        mistral_base_url="https://api.mistral.ai/v1",
        max_transcript_chars=90_000,
        http_timeout=10,
        max_parallel=1,
        auth_user=None,
        auth_password=None,
        cookies_file=None,
        proxy=None,
    )
    base.update(overrides)
    return Settings(**base)


def make_video(title: str = "Original clickbait!!!") -> Video:
    return Video(
        id=VIDEO_ID,
        title=title,
        channel="Test Channel",
        channel_url=None,
        duration=213,
        thumbnail=f"https://i.ytimg.com/vi/{VIDEO_ID}/maxresdefault.jpg",
        url=f"https://www.youtube.com/watch?v={VIDEO_ID}",
        published_at="2025-11-04",
        description="Description",
        transcript=Transcript(text="A transcript", source="auto", language="en"),
    )


def test_clean_title_removes_formatting_markers():
    assert clean_title(">iPhone >15 >Pro review") == "iPhone 15 Pro review"
    assert clean_title("  spaced   out  ") == "spaced out"
    # A bare comparison-ish > with spaces either side is left alone.
    assert clean_title("5 > 3 explained") == "5 > 3 explained"


def test_parse_branding_uses_best_title_and_thumbnail():
    payload = {
        "titles": [
            {"title": ">Rick Astley - Never gonna give you up", "original": False, "votes": 4, "locked": False},
            {"title": "Rick Astley - Never Gonna Give You Up (Official Video)", "original": False, "votes": 2, "locked": False},
        ],
        "thumbnails": [
            # Locked submissions win over higher-voted originals, matching DeArrow.
            {"timestamp": 3.92349, "original": False, "votes": 2, "locked": True},
            {"timestamp": None, "original": True, "votes": 9, "locked": False},
        ],
    }
    branding = parse_branding(payload)
    assert branding is not None
    assert branding.title == "Rick Astley - Never gonna give you up"
    assert branding.title_votes == 4
    assert branding.thumbnail_time == pytest.approx(3.92349)


def test_parse_branding_keeps_original_thumbnail_when_it_has_more_votes():
    payload = {
        "thumbnails": [
            {"timestamp": 12.0, "original": False, "votes": 1, "locked": False},
            {"timestamp": None, "original": True, "votes": 9, "locked": False},
        ]
    }
    assert parse_branding(payload) is None


def test_parse_branding_prefers_locked_submissions():
    payload = {
        "titles": [
            {"title": "Popular but unlocked", "original": False, "votes": 40, "locked": False},
            {"title": "Locked by a VIP", "original": False, "votes": 1, "locked": True},
        ]
    }
    branding = parse_branding(payload)
    assert branding is not None
    assert branding.title == "Locked by a VIP"
    assert branding.title_locked is True


def test_parse_branding_respects_original_votes():
    payload = {
        "titles": [
            {"title": "Some submission", "original": False, "votes": 1, "locked": False},
            {"title": None, "original": True, "votes": 25, "locked": False},
        ],
        "thumbnails": [{"timestamp": None, "original": True, "votes": 25, "locked": False}],
    }
    assert parse_branding(payload) is None


def test_parse_branding_min_votes():
    payload = {"titles": [{"title": "Fresh submission", "original": False, "votes": 0, "locked": False}]}
    assert parse_branding(payload, min_votes=1) is None
    assert parse_branding(payload, min_votes=0).title == "Fresh submission"


def test_parse_branding_handles_junk():
    assert parse_branding(None) is None
    assert parse_branding({}) is None
    assert parse_branding({"titles": "nope", "thumbnails": []}) is None
    assert parse_branding({"titles": [{"title": "", "votes": 3}]}) is None


def test_thumbnail_url_includes_fallback_poster():
    url = thumbnail_url(VIDEO_ID, 3.92349)
    assert url.startswith("https://dearrow-thumb.ajay.app/api/v1/getThumbnail?")
    assert "videoID=dQw4w9WgXcQ" in url
    assert "time=3.923" in url
    assert "redirectUrl=https%3A%2F%2Fi.ytimg.com%2Fvi%2FdQw4w9WgXcQ%2Fhqdefault.jpg" in url


def test_apply_branding_overlays_and_keeps_the_original():
    video = make_video()
    branding = Branding(title="Crowd title", title_votes=7, thumbnail_time=12.5, thumbnail_votes=4)

    result = apply_branding(video, branding)

    assert result.title == "Crowd title"
    assert result.original_title == "Original clickbait!!!"
    assert result.title_source == "dearrow"
    assert result.title_votes == 7
    assert result.thumbnail_source == "dearrow"
    assert "time=12.500" in result.thumbnail


def test_apply_branding_ignores_identical_titles_but_keeps_thumbnails():
    video = make_video("Same title")
    branding = Branding(title="same TITLE", thumbnail_time=5)

    result = apply_branding(video, branding)

    assert result.title == "Same title"
    assert result.title_source == "youtube"
    assert result.original_title is None
    assert result.thumbnail_source == "dearrow"


def test_apply_branding_without_data_is_a_noop():
    video = make_video()
    result = apply_branding(video, None)
    assert result.title == "Original clickbait!!!"
    assert result.title_source == "youtube"
    assert result.thumbnail_source == "youtube"


def make_branding_payload():
    return {
        "titles": [{"title": "Crowd title", "original": False, "votes": 3, "locked": False}],
        "thumbnails": [{"timestamp": 9.5, "original": False, "votes": 2, "locked": False}],
    }


def test_parse_branding_can_skip_thumbnails():
    branding = parse_branding(make_branding_payload(), thumbnails=False)
    assert branding is not None
    assert branding.title == "Crowd title"
    assert branding.thumbnail_time is None


def test_parse_branding_can_skip_titles():
    branding = parse_branding(make_branding_payload(), titles=False)
    assert branding is not None
    assert branding.title is None
    assert branding.thumbnail_time == 9.5


def test_parse_branding_returns_none_when_both_disabled():
    assert parse_branding(make_branding_payload(), titles=False, thumbnails=False) is None


def test_settings_default_to_titles_on_and_thumbnails_off():
    settings = make_settings()
    assert settings.dearrow_enabled is True
    assert settings.dearrow_titles is True
    assert settings.dearrow_thumbnails is False


async def test_fetch_branding_parses_a_response():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["videoID"] == VIDEO_ID
        assert "yt-summarizer" in request.headers["user-agent"]
        return httpx.Response(
            200,
            json={
                "titles": [{"title": "Crowd title", "original": False, "votes": 3, "locked": False}],
                "thumbnails": [{"timestamp": 9.5, "original": False, "votes": 1, "locked": False}],
            },
        )

    branding = await fetch_branding(
        VIDEO_ID,
        make_settings(dearrow_thumbnails=True),
        transport=httpx.MockTransport(handler),
    )
    assert branding is not None
    assert branding.title == "Crowd title"
    assert branding.thumbnail_time == 9.5


async def test_fetch_branding_keeps_youtube_thumbnail_by_default():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=make_branding_payload())

    branding = await fetch_branding(
        VIDEO_ID, make_settings(), transport=httpx.MockTransport(handler)
    )
    assert branding is not None
    assert branding.title == "Crowd title"
    assert branding.thumbnail_time is None


async def test_fetch_branding_handles_404_and_errors():
    def not_found(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    assert (
        await fetch_branding(VIDEO_ID, make_settings(), transport=httpx.MockTransport(not_found))
        is None
    )

    def broken(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=_request)

    assert (
        await fetch_branding(VIDEO_ID, make_settings(), transport=httpx.MockTransport(broken))
        is None
    )


async def test_fetch_branding_is_skipped_when_titles_and_thumbnails_are_off():
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    result = await fetch_branding(
        VIDEO_ID,
        make_settings(dearrow_titles=False, dearrow_thumbnails=False),
        transport=httpx.MockTransport(handler),
    )
    assert result is None
    assert called is False


async def test_fetch_branding_is_skipped_when_disabled():
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    result = await fetch_branding(
        VIDEO_ID,
        make_settings(dearrow_enabled=False),
        transport=httpx.MockTransport(handler),
    )
    assert result is None
    assert called is False


def test_dearrow_module_exports_thumbnail_endpoint():
    assert dearrow.THUMBNAIL_ENDPOINT.startswith("https://dearrow-thumb.ajay.app/")
