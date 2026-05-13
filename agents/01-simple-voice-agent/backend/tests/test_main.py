from fastapi.testclient import TestClient

from app.main import app
from app.voice_pipeline import VoiceTurn, get_voice_pipeline


class FakePipeline:
    def run_turn(self, audio_bytes: bytes, filename: str) -> VoiceTurn:
        if audio_bytes == b"fail":
            raise RuntimeError("provider exploded")

        return VoiceTurn(
            transcript="hello assistant",
            reply="Hello, I am ready.",
            audio=b"fake-mp3-bytes",
        )


def override_pipeline() -> FakePipeline:
    return FakePipeline()


client = TestClient(app)


def setup_module() -> None:
    app.dependency_overrides[get_voice_pipeline] = override_pipeline


def teardown_module() -> None:
    app.dependency_overrides.clear()


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_rejects_missing_audio() -> None:
    response = client.post("/api/voice/simple-turn")

    assert response.status_code == 422


def test_rejects_unsupported_content_type() -> None:
    response = client.post(
        "/api/voice/simple-turn",
        files={"audio": ("note.txt", b"hello", "text/plain")},
    )

    assert response.status_code == 415


def test_rejects_empty_audio() -> None:
    response = client.post(
        "/api/voice/simple-turn",
        files={"audio": ("empty.webm", b"", "audio/webm")},
    )

    assert response.status_code == 400


def test_returns_audio_and_metadata_headers() -> None:
    response = client.post(
        "/api/voice/simple-turn",
        files={"audio": ("recording.webm", b"audio-bytes", "audio/webm")},
    )

    assert response.status_code == 200
    assert response.content == b"fake-mp3-bytes"
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["x-transcript"] == "hello%20assistant"
    assert response.headers["x-reply"] == "Hello%2C%20I%20am%20ready."


def test_surfaces_pipeline_failures() -> None:
    response = client.post(
        "/api/voice/simple-turn",
        files={"audio": ("recording.webm", b"fail", "audio/webm")},
    )

    assert response.status_code == 500
    assert response.json()["detail"] == "provider exploded"
