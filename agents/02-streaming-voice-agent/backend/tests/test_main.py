import asyncio
import json
from collections.abc import AsyncIterator

from fastapi.testclient import TestClient

from app.main import app
from app.voice_pipeline import RealtimeTranscriptionSession, get_voice_pipeline


class FakeConnection:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_raw(self, data: str | bytes) -> None:
        self.sent.append(data.decode() if isinstance(data, bytes) else data)

    async def recv(self):
        await asyncio.sleep(60)

    async def close(self) -> None:
        return None


class FakeRealtimeEvent:
    def __init__(self, event_type: str, transcript: str = "", delta: str = "") -> None:
        self.type = event_type
        self.transcript = transcript
        self.delta = delta


class QueuedConnection(FakeConnection):
    def __init__(self) -> None:
        super().__init__()
        self.events: asyncio.Queue[FakeRealtimeEvent] = asyncio.Queue()

    async def recv(self):
        return await self.events.get()


class FakeTranscriptionSession:
    def __init__(self, on_delta):
        self.on_delta = on_delta
        self.audio = b""

    async def append_audio(self, pcm_bytes: bytes) -> None:
        self.audio += pcm_bytes
        if pcm_bytes == b"pcm":
            await self.on_delta("hello ")

    async def finish(self) -> str:
        if self.audio == b"fail":
            raise RuntimeError("provider exploded")
        if self.audio == b"empty":
            return ""
        return "hello streaming assistant"

    async def close(self) -> None:
        return None


class FakePipeline:
    async def start_transcription(self, on_delta) -> FakeTranscriptionSession:
        return FakeTranscriptionSession(on_delta)

    async def stream_reply_text(self, transcript: str) -> AsyncIterator[str]:
        for delta in ("Hello there. ", "Streaming is working."):
            yield delta

    async def stream_speech(self, text: str) -> AsyncIterator[bytes]:
        yield f"audio:{text}".encode()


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


def test_websocket_emits_session_ready() -> None:
    with client.websocket_connect("/ws/voice/stream-turn") as websocket:
        assert websocket.receive_json() == {"type": "session.ready"}


def test_transcription_session_uses_server_vad() -> None:
    async def noop_delta(delta: str) -> None:
        return None

    async def exercise_session() -> FakeConnection:
        connection = FakeConnection()
        session = RealtimeTranscriptionSession(connection, noop_delta)
        try:
            await session.configure()
        finally:
            await session.close()
        return connection

    connection = asyncio.run(exercise_session())

    payload = json.loads(connection.sent[0])
    assert payload["type"] == "transcription_session.update"
    session = payload["session"]
    assert session["input_audio_format"] == "pcm16"
    assert session["input_audio_transcription"]["model"] == "gpt-4o-mini-transcribe"
    assert session["turn_detection"]["type"] == "server_vad"
    assert session["turn_detection"]["silence_duration_ms"] == 500
    assert session["input_audio_noise_reduction"] == {"type": "near_field"}


def test_transcription_session_returns_all_vad_segments() -> None:
    async def noop_delta(delta: str) -> None:
        return None

    async def exercise_session() -> str:
        connection = QueuedConnection()
        session = RealtimeTranscriptionSession(connection, noop_delta)
        try:
            await session.append_audio(b"before pause")
            await connection.events.put(
                FakeRealtimeEvent(
                    "conversation.item.input_audio_transcription.completed",
                    transcript="before pause",
                )
            )
            await asyncio.sleep(0)

            await session.append_audio(b"after pause")
            final_transcript_task = asyncio.create_task(session.finish())
            await asyncio.sleep(0)
            await connection.events.put(
                FakeRealtimeEvent(
                    "conversation.item.input_audio_transcription.completed",
                    transcript="after pause",
                )
            )
            return await final_transcript_task
        finally:
            await session.close()

    assert asyncio.run(exercise_session()) == "before pause after pause"


def test_websocket_rejects_turn_end_without_audio() -> None:
    with client.websocket_connect("/ws/voice/stream-turn") as websocket:
        websocket.receive_json()

        websocket.send_json({"type": "turn.start", "audioFormat": "pcm16", "sampleRate": 24000})
        websocket.send_json({"type": "turn.end"})

        assert websocket.receive_json() == {
            "type": "error",
            "message": "No audio chunks were received.",
        }


def test_websocket_streams_text_and_audio_chunks() -> None:
    with client.websocket_connect("/ws/voice/stream-turn") as websocket:
        assert websocket.receive_json() == {"type": "session.ready"}

        websocket.send_json({"type": "turn.start", "audioFormat": "pcm16", "sampleRate": 24000})
        websocket.send_bytes(b"pcm")
        assert websocket.receive_json() == {"type": "transcript.delta", "text": "hello "}
        assert websocket.receive_json() == {
            "type": "audio.received",
            "chunks": 1,
            "bytes": 3,
        }

        websocket.send_json({"type": "turn.end"})

        assert websocket.receive_json() == {
            "type": "transcript.final",
            "text": "hello streaming assistant",
        }
        assert websocket.receive_json() == {"type": "assistant.delta", "text": "Hello there. "}
        assert websocket.receive_json() == {"type": "audio.start", "mimeType": "audio/mpeg"}
        assert websocket.receive_bytes() == b"audio:Hello there."
        assert websocket.receive_json() == {
            "type": "assistant.delta",
            "text": "Streaming is working.",
        }
        assert websocket.receive_bytes() == b"audio:Streaming is working."
        assert websocket.receive_json() == {"type": "audio.end"}
        assert websocket.receive_json() == {
            "type": "assistant.final",
            "text": "Hello there. Streaming is working.",
        }
        assert websocket.receive_json() == {"type": "turn.complete"}


def test_websocket_surfaces_pipeline_failures() -> None:
    with client.websocket_connect("/ws/voice/stream-turn") as websocket:
        websocket.receive_json()

        websocket.send_json({"type": "turn.start", "audioFormat": "pcm16", "sampleRate": 24000})
        websocket.send_bytes(b"fail")
        websocket.receive_json()
        websocket.send_json({"type": "turn.end"})

        assert websocket.receive_json() == {
            "type": "error",
            "message": "provider exploded",
        }


def test_websocket_skips_llm_when_transcript_is_empty() -> None:
    with client.websocket_connect("/ws/voice/stream-turn") as websocket:
        websocket.receive_json()

        websocket.send_json({"type": "turn.start", "audioFormat": "pcm16", "sampleRate": 24000})
        websocket.send_bytes(b"empty")
        websocket.receive_json()
        websocket.send_json({"type": "turn.end"})

        assert websocket.receive_json() == {"type": "transcript.final", "text": ""}
        assert websocket.receive_json() == {
            "type": "error",
            "message": "No speech was transcribed. Try speaking again.",
        }
        assert websocket.receive_json() == {"type": "turn.complete"}
