import pytest

from app import youtube
from app.config import Settings
from app.youtube import VideoError, fetch_video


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


def minimal_info(video_id: str = "aaaaaaaaaaa") -> dict:
    return {
        "id": video_id,
        "title": "A test video",
        "channel": "Test Channel",
        "description": "A description of the video.",
        "duration": 125,
        "upload_date": "20260102",
    }


def test_metadata_only_extraction_ignores_missing_formats():
    opts = youtube._player_opts(make_settings(), None)
    assert opts["ignore_no_formats_error"] is True
    assert opts["skip_download"] is True
    assert opts["noplaylist"] is True


def test_player_client_is_passed_through():
    opts = youtube._player_opts(make_settings(), "web_embedded")
    assert opts["extractor_args"] == {"youtube": {"player_client": ["web_embedded"]}}


def test_format_error_is_retried_with_another_player_client(monkeypatch):
    calls: list[str | None] = []

    def fake_extract(video_id, settings, player_client=None):
        calls.append(player_client)
        if player_client is None:
            raise VideoError(
                "ytdlp_error",
                "Could not read the video from YouTube: Requested format is not available. "
                "Use --list-formats to see available formats",
            )
        return minimal_info(video_id)

    monkeypatch.setattr(youtube, "_extract_info", fake_extract)
    monkeypatch.setattr(
        youtube,
        "_caption_text",
        lambda info, **kwargs: ("A plausible transcript with plenty of words in it. " * 4, "auto", "en"),
    )

    video = fetch_video("aaaaaaaaaaa", make_settings())

    assert calls == [None, "web_embedded"]
    assert video.title == "A test video"
    assert video.transcript.source == "auto"
    assert video.published_at == "2026-01-02"


def test_format_error_surfaces_a_friendly_message_when_every_client_fails(monkeypatch):
    def always_format_error(*_args, **_kwargs):
        raise VideoError("ytdlp_error", "Requested format is not available")

    monkeypatch.setattr(youtube, "_extract_info", always_format_error)

    with pytest.raises(VideoError) as excinfo:
        fetch_video("aaaaaaaaaaa", make_settings())

    assert excinfo.value.code == "unavailable"
    assert "format" in excinfo.value.message.lower()
    assert "list-formats" not in excinfo.value.message.lower()


def test_unrelated_errors_are_not_retried(monkeypatch):
    calls = []

    def fake_extract(*_args, **_kwargs):
        calls.append(1)
        raise VideoError("unavailable", "This video is unavailable, private, or removed.")

    monkeypatch.setattr(youtube, "_extract_info", fake_extract)

    with pytest.raises(VideoError) as excinfo:
        fetch_video("aaaaaaaaaaa", make_settings())

    assert excinfo.value.code == "unavailable"
    assert len(calls) == 1


def test_description_is_used_when_no_captions_exist(monkeypatch):
    monkeypatch.setattr(youtube, "_extract_info", lambda video_id, _settings, player_client=None: minimal_info(video_id))
    monkeypatch.setattr(youtube, "_caption_text", lambda info, **kwargs: None)

    video = fetch_video("aaaaaaaaaaa", make_settings())

    assert video.transcript.source == "description"
    assert video.transcript.inferred is True
    assert "description of the video" in video.transcript.text


def test_placeholder_metadata_is_treated_as_unavailable():
    with pytest.raises(VideoError) as excinfo:
        youtube._ensure_real_info(
            {"title": "youtube video #aaaaaaaaaaa", "extractor": "youtube"}, "aaaaaaaaaaa"
        )
    assert excinfo.value.code == "unavailable"

    with pytest.raises(VideoError):
        youtube._ensure_real_info({"title": "youtube-tab video #aaaaaaaaaaa"}, "aaaaaaaaaaa")

    # Real metadata passes through untouched.
    youtube._ensure_real_info({"title": "youtube video #aaaaaaaaaaa explained"}, "aaaaaaaaaaa")
    youtube._ensure_real_info({"title": "A real title"}, "aaaaaaaaaaa")


def test_dates_and_titles_are_normalised():
    assert youtube._normalise_date("20261013") == "2026-10-13"
    assert youtube._normalise_date("2026-10-13") == "2026-10-13"
    assert youtube._normalise_date(None) is None
    assert youtube._normalise_date("nonsense") is None
    assert youtube._clean_title("  Hello\u200b   world  ") == "Hello world"
