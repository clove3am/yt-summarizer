import base64
import dataclasses

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.dearrow import Branding
from app.summarize import Summary, SummaryError
from app.youtube import Transcript, Video, VideoError


def make_video() -> Video:
    return Video(
        id="aaaaaaaaaaa",
        title="A test video",
        channel="Test Channel",
        channel_url="https://www.youtube.com/@test",
        duration=125,
        thumbnail="https://i.ytimg.com/vi/aaaaaaaaaaa/hqdefault.jpg",
        url="https://www.youtube.com/watch?v=aaaaaaaaaaa",
        published_at="2026-01-02",
        description="Description",
        transcript=Transcript(text="A transcript", source="auto", language="en", inferred=False),
    )


@pytest.fixture(autouse=True)
def no_dearrow(monkeypatch):
    """Keep tests offline; individual tests can override this."""

    async def none(*_args, **_kwargs):
        return None

    monkeypatch.setattr(main_module, "fetch_branding", none)


@pytest.fixture()
def client():
    with TestClient(main_module.app) as test_client:
        yield test_client


@pytest.fixture()
def configured(monkeypatch):
    monkeypatch.setattr(
        main_module,
        "settings",
        dataclasses.replace(main_module.settings, mistral_api_key="test-key"),
    )


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["model"]
    assert body["ytdlp"]
    assert "mistralConfigured" in body
    assert "dearrowEnabled" in body
    assert "dearrowTitles" in body
    assert "dearrowThumbnails" in body
    assert response.headers["cache-control"] == "no-store"


def test_index_and_assets_are_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Watch Later Digest" in page.text

    assert client.get("/app.js").status_code == 200
    assert client.get("/lib.js").status_code == 200
    assert client.get("/styles.css").status_code == 200


def test_rejects_bad_video_id(client):
    response = client.post("/api/summarize", json={"id": "nope"})
    assert response.status_code == 400
    assert response.json()["code"] == "bad_id"


def test_successful_summary(client, configured, monkeypatch):
    monkeypatch.setattr(main_module, "fetch_video", lambda *_: make_video())

    async def fake_summarise(_video, _settings):
        return (
            Summary(
                bullets=["One point.", "Two point.", "Three point."],
                model="mistral-small-latest",
                source="auto",
                inferred=False,
            ),
            False,
        )

    monkeypatch.setattr(main_module, "summarise", fake_summarise)

    response = client.post("/api/summarize", json={"id": "aaaaaaaaaaa"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    video = body["video"]
    assert video["id"] == "aaaaaaaaaaa"
    assert video["title"] == "A test video"
    assert video["summary"]["bullets"] == ["One point.", "Two point.", "Three point."]
    assert video["summary"]["source"] == "auto"
    assert video["summary"]["inferred"] is False
    assert video["url"] == "https://www.youtube.com/watch?v=aaaaaaaaaaa"
    assert video["titleSource"] == "youtube"
    assert video["originalTitle"] is None
    assert video["thumbnailSource"] == "youtube"


def test_dearrow_branding_is_included_in_the_payload(client, configured, monkeypatch):
    monkeypatch.setattr(main_module, "fetch_video", lambda *_: make_video())

    async def crowd(*_args, **_kwargs):
        return Branding(title="Crowd title", title_votes=6, thumbnail_time=4.2, thumbnail_votes=2)

    monkeypatch.setattr(main_module, "fetch_branding", crowd)

    async def fake_summarise(_video, _settings):
        return (
            Summary(
                bullets=["One point.", "Two point.", "Three point."],
                model="mistral-small-latest",
                source="auto",
                inferred=False,
            ),
            False,
        )

    monkeypatch.setattr(main_module, "summarise", fake_summarise)

    body = client.post("/api/summarize", json={"id": "aaaaaaaaaaa"}).json()
    video = body["video"]
    assert video["title"] == "Crowd title"
    assert video["originalTitle"] == "A test video"
    assert video["titleSource"] == "dearrow"
    assert video["titleVotes"] == 6
    assert video["thumbnailSource"] == "dearrow"
    assert "dearrow-thumb.ajay.app" in video["thumbnail"], video["thumbnail"]


def test_unavailable_video_maps_to_422(client, configured, monkeypatch):
    def boom(*_args, **_kwargs):
        raise VideoError("unavailable", "This video is unavailable, private, or removed.")

    monkeypatch.setattr(main_module, "fetch_video", boom)
    response = client.post("/api/summarize", json={"id": "aaaaaaaaaaa"})
    assert response.status_code == 422
    assert response.json()["code"] == "unavailable"


def test_ytdlp_failure_maps_to_502(client, configured, monkeypatch):
    def boom(*_args, **_kwargs):
        raise VideoError("ytdlp_error", "Could not read the video from YouTube.")

    monkeypatch.setattr(main_module, "fetch_video", boom)
    response = client.post("/api/summarize", json={"id": "aaaaaaaaaaa"})
    assert response.status_code == 502


def test_missing_api_key_maps_to_503(client, monkeypatch):
    monkeypatch.setattr(main_module, "fetch_video", lambda *_: make_video())

    async def fake_summarise(_video, _settings):
        raise SummaryError("no_api_key", "MISTRAL_API_KEY is not set on the server.")

    monkeypatch.setattr(main_module, "summarise", fake_summarise)
    response = client.post("/api/summarize", json={"id": "aaaaaaaaaaa"})
    assert response.status_code == 503
    assert response.json()["code"] == "no_api_key"


def test_basic_auth_when_configured(client, monkeypatch):
    monkeypatch.setattr(
        main_module,
        "settings",
        dataclasses.replace(
            main_module.settings, auth_user="user", auth_password="secret", mistral_api_key="k"
        ),
    )

    unauthorised = client.get("/")
    assert unauthorised.status_code == 401
    assert unauthorised.headers["www-authenticate"].startswith("Basic")

    # Health stays open so container healthchecks keep working.
    assert client.get("/api/health").status_code == 200

    token = base64.b64encode(b"user:secret").decode()
    assert client.get("/", headers={"Authorization": f"Basic {token}"}).status_code == 200

    bad = base64.b64encode(b"user:wrong").decode()
    assert client.get("/", headers={"Authorization": f"Basic {bad}"}).status_code == 401
