from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable
from collections.abc import AsyncIterator

from openai import AsyncOpenAI
from openai.resources.realtime.realtime import AsyncRealtimeConnection

from .config import settings
from .logging_config import get_logger


logger = get_logger(__name__)

TranscriptionDeltaHandler = Callable[[str], Awaitable[None]]


class RealtimeTranscriptionSession:
    def __init__(
        self,
        connection: AsyncRealtimeConnection,
        on_delta: TranscriptionDeltaHandler,
    ) -> None:
        self.connection = connection
        self.on_delta = on_delta
        self._completed_segments: list[str] = []
        self._segment_event = asyncio.Event()
        self._has_uncommitted_audio = False
        self._receiver_task = asyncio.create_task(self._receive_events())

    async def configure(self) -> None:
        logger.debug("Configuring realtime transcription model %s.", settings.transcription_model)
        await self.connection.send_raw(
            json.dumps(
                {
                    "type": "transcription_session.update",
                    "session": {
                        "input_audio_format": "pcm16",
                        "input_audio_transcription": {
                            "model": settings.transcription_model,
                        },
                        "turn_detection": {
                            "type": "server_vad",
                            "threshold": settings.vad_threshold,
                            "prefix_padding_ms": settings.vad_prefix_padding_ms,
                            "silence_duration_ms": settings.vad_silence_duration_ms,
                        },
                        "input_audio_noise_reduction": {
                            "type": "near_field",
                        },
                    },
                }
            )
        )

    async def append_audio(self, pcm_bytes: bytes) -> None:
        self._has_uncommitted_audio = True
        await self.connection.send_raw(
            json.dumps(
                {
                    "type": "input_audio_buffer.append",
                    "audio": base64.b64encode(pcm_bytes).decode("ascii"),
                }
            )
        )

    async def finish(self) -> str:
        should_wait_for_final_segment = self._has_uncommitted_audio
        if should_wait_for_final_segment:
            self._segment_event.clear()
        await self.connection.send_raw(json.dumps({"type": "input_audio_buffer.commit"}))
        if should_wait_for_final_segment:
            try:
                await asyncio.wait_for(self._segment_event.wait(), timeout=2)
            except TimeoutError:
                logger.debug("No additional transcription segment arrived after final commit.")

        return " ".join(self._completed_segments).strip()

    async def close(self) -> None:
        self._receiver_task.cancel()
        await self.connection.close()

    async def _receive_events(self) -> None:
        try:
            while True:
                event = await self.connection.recv()
                event_type = getattr(event, "type", "")

                if event_type in {
                    "conversation.item.input_audio_transcription.delta",
                    "transcript.text.delta",
                }:
                    delta = getattr(event, "delta", "") or getattr(event, "text", "")
                    if delta:
                        await self.on_delta(delta)
                    continue

                if event_type in {
                    "conversation.item.input_audio_transcription.completed",
                    "transcript.text.done",
                }:
                    transcript = getattr(event, "transcript", "") or getattr(event, "text", "")
                    if transcript.strip():
                        self._completed_segments.append(transcript.strip())
                        self._has_uncommitted_audio = False
                        self._segment_event.set()
                    continue

                if event_type == "error":
                    error = getattr(event, "error", None)
                    message = getattr(error, "message", "Realtime transcription failed.")
                    logger.error("Realtime transcription error: %s", message)
                    continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Realtime transcription receiver failed: %s", exc)


class StreamingVoicePipeline:
    def __init__(self, api_key: str) -> None:
        self.client = AsyncOpenAI(api_key=api_key)

    async def start_transcription(
        self,
        on_delta: TranscriptionDeltaHandler,
    ) -> RealtimeTranscriptionSession:
        connection = await self.client.realtime.connect(
            extra_query={"intent": "transcription"},
            extra_headers={"OpenAI-Beta": "realtime=v1"},
        ).enter()
        session = RealtimeTranscriptionSession(connection=connection, on_delta=on_delta)
        await session.configure()
        return session

    async def stream_reply_text(self, transcript: str) -> AsyncIterator[str]:
        logger.debug("Streaming response model %s.", settings.response_model)
        stream = await self.client.responses.create(
            model=settings.response_model,
            instructions=(
                "You are a concise, friendly voice assistant for a streaming voice demo. "
                "Answer naturally in two or three short sentences."
            ),
            input=transcript,
            stream=True,
        )

        async for event in stream:
            if getattr(event, "type", "") == "response.output_text.delta":
                delta = getattr(event, "delta", "")
                if delta:
                    yield delta

    async def stream_speech(self, text: str) -> AsyncIterator[bytes]:
        logger.debug("Streaming TTS model %s with voice %s.", settings.tts_model, settings.tts_voice)
        async with self.client.audio.speech.with_streaming_response.create(
            model=settings.tts_model,
            voice=settings.tts_voice,
            input=text,
            response_format="mp3",
            instructions="Speak clearly, warmly, and at a relaxed pace.",
        ) as response:
            async for chunk in response.iter_bytes(chunk_size=settings.tts_audio_chunk_bytes):
                if chunk:
                    yield chunk


def get_voice_pipeline() -> StreamingVoicePipeline:
    if not settings.openai_api_key:
        logger.error("OPENAI_API_KEY is not configured.")
        raise RuntimeError("OPENAI_API_KEY is not configured.")
    return StreamingVoicePipeline(api_key=settings.openai_api_key)
