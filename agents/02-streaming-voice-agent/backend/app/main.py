from __future__ import annotations

import json
import re
from typing import Annotated

from fastapi import Depends, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .logging_config import configure_logging, get_logger
from .voice_pipeline import (
    RealtimeTranscriptionSession,
    StreamingVoicePipeline,
    get_voice_pipeline,
)


configure_logging()
logger = get_logger(__name__)

SENTENCE_PATTERN = re.compile(r"(.+?[.!?])(\s+|$)", re.DOTALL)
PHRASE_BREAKS = (",", ";", ":")

app = FastAPI(title="Streaming Voice Agent")

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.allowed_origins),
    allow_credentials=True,
    allow_methods=["POST", "GET"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws/voice/stream-turn")
async def stream_voice_turn(
    websocket: WebSocket,
    pipeline: Annotated[StreamingVoicePipeline, Depends(get_voice_pipeline)],
) -> None:
    await websocket.accept()
    await send_event(websocket, "session.ready")

    audio_chunk_count = 0
    audio_bytes_count = 0
    transcription_session: RealtimeTranscriptionSession | None = None
    receiving_turn = False

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                logger.info("Streaming WebSocket disconnected.")
                break

            if message.get("bytes") is not None:
                if not receiving_turn:
                    await send_event(websocket, "error", message="Send turn.start before audio chunks.")
                    continue

                chunk = message["bytes"] or b""
                if chunk:
                    audio_chunk_count += 1
                    audio_bytes_count += len(chunk)
                    if transcription_session:
                        await transcription_session.append_audio(chunk)
                    await send_event(
                        websocket,
                        "audio.received",
                        chunks=audio_chunk_count,
                        bytes=audio_bytes_count,
                    )
                continue

            if message.get("text") is None:
                continue

            event = parse_client_event(message["text"])
            event_type = event.get("type")

            if event_type == "turn.start":
                if transcription_session:
                    await transcription_session.close()
                audio_chunk_count = 0
                audio_bytes_count = 0
                receiving_turn = True
                transcription_session = await pipeline.start_transcription(
                    on_delta=lambda delta: send_event(websocket, "transcript.delta", text=delta)
                )
                logger.info("Started streaming turn with realtime PCM transcription.")
                continue

            if event_type == "turn.end":
                if audio_chunk_count == 0 or not transcription_session:
                    await send_event(websocket, "error", message="No audio chunks were received.")
                    receiving_turn = False
                    continue

                receiving_turn = False
                await process_turn(
                    websocket=websocket,
                    pipeline=pipeline,
                    transcription_session=transcription_session,
                    audio_bytes_count=audio_bytes_count,
                )
                await transcription_session.close()
                transcription_session = None
                audio_chunk_count = 0
                audio_bytes_count = 0
                continue

            await send_event(websocket, "error", message=f"Unknown event type: {event_type}")
    except WebSocketDisconnect:
        logger.info("Streaming WebSocket disconnected.")
    finally:
        if transcription_session:
            await transcription_session.close()


async def process_turn(
    websocket: WebSocket,
    pipeline: StreamingVoicePipeline,
    transcription_session: RealtimeTranscriptionSession,
    audio_bytes_count: int,
) -> None:
    if audio_bytes_count > settings.max_upload_bytes:
        await send_event(websocket, "error", message="Audio is too large. Keep turns under 25 MB.")
        return

    try:
        logger.info("Processing streaming turn (%d bytes).", audio_bytes_count)
        transcript = await transcription_session.finish()
        await send_event(websocket, "transcript.final", text=transcript)

        if not transcript:
            logger.info("Skipping assistant response because no speech was transcribed.")
            await send_event(websocket, "error", message="No speech was transcribed. Try speaking again.")
            await send_event(websocket, "turn.complete")
            return

        assistant_parts: list[str] = []
        speech_buffer = ""
        audio_started = False

        async for delta in pipeline.stream_reply_text(transcript):
            assistant_parts.append(delta)
            speech_buffer += delta
            await send_event(websocket, "assistant.delta", text=delta)

            segments, speech_buffer = pop_speakable_segments(speech_buffer)
            for segment in segments:
                if not audio_started:
                    await send_event(websocket, "audio.start", mimeType="audio/mpeg")
                    audio_started = True
                async for audio_chunk in pipeline.stream_speech(segment):
                    await websocket.send_bytes(audio_chunk)

        final_segments, speech_buffer = pop_speakable_segments(speech_buffer, force=True)
        for segment in final_segments:
            if not audio_started:
                await send_event(websocket, "audio.start", mimeType="audio/mpeg")
                audio_started = True
            async for audio_chunk in pipeline.stream_speech(segment):
                await websocket.send_bytes(audio_chunk)

        if audio_started:
            await send_event(websocket, "audio.end")

        await send_event(websocket, "assistant.final", text="".join(assistant_parts).strip())
        await send_event(websocket, "turn.complete")
        logger.info("Completed streaming turn.")
    except RuntimeError as exc:
        logger.exception("Streaming voice pipeline configuration error.")
        await send_event(websocket, "error", message=str(exc))
    except Exception:
        logger.exception("Streaming voice pipeline provider call failed.")
        await send_event(websocket, "error", message="Voice pipeline failed while calling the AI provider.")


def parse_client_event(message: str) -> dict[str, object]:
    try:
        event = json.loads(message)
    except json.JSONDecodeError:
        return {"type": "invalid"}

    if not isinstance(event, dict):
        return {"type": "invalid"}

    return event


async def send_event(websocket: WebSocket, event_type: str, **payload: object) -> None:
    await websocket.send_json({"type": event_type, **payload})


def pop_speakable_segments(buffer: str, force: bool = False) -> tuple[list[str], str]:
    segments: list[str] = []
    remainder = buffer

    while True:
        match = SENTENCE_PATTERN.match(remainder)
        if not match:
            break
        segment = match.group(1).strip()
        if segment:
            segments.append(segment)
        remainder = remainder[match.end() :]

    if not segments and len(remainder) >= 180:
        split_at = max(remainder.rfind(mark) for mark in PHRASE_BREAKS)
        if split_at < 80:
            split_at = remainder.rfind(" ", 0, 180)
        if split_at >= 80:
            segments.append(remainder[: split_at + 1].strip())
            remainder = remainder[split_at + 1 :]

    if force and remainder.strip():
        segments.append(remainder.strip())
        remainder = ""

    return segments, remainder
