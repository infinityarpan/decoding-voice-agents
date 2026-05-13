from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

from .config import settings
from .logging_config import configure_logging, get_logger
from .voice_pipeline import OpenAIVoicePipeline, get_voice_pipeline


configure_logging()
logger = get_logger(__name__)

SUPPORTED_AUDIO_TYPES = {
    "audio/webm",
    "audio/wav",
    "audio/x-wav",
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/x-m4a",
}

app = FastAPI(title="Simple Voice Agent")

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.allowed_origins),
    allow_credentials=True,
    allow_methods=["POST", "GET"],
    allow_headers=["*"],
    expose_headers=["X-Transcript", "X-Reply"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/voice/simple-turn")
async def simple_voice_turn(
    audio: Annotated[UploadFile, File()],
    pipeline: Annotated[OpenAIVoicePipeline, Depends(get_voice_pipeline)],
) -> Response:
    content_type = (audio.content_type or "").split(";")[0].lower()
    logger.info(
        "Received voice turn upload: filename=%s content_type=%s",
        audio.filename,
        content_type or "unknown",
    )

    if content_type not in SUPPORTED_AUDIO_TYPES:
        logger.warning("Rejected unsupported audio type: %s", audio.content_type or "unknown")
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported audio type: {audio.content_type or 'unknown'}",
        )

    audio_bytes = await audio.read()
    if not audio_bytes:
        logger.warning("Rejected empty audio upload: filename=%s", audio.filename)
        raise HTTPException(status_code=400, detail="Audio file is empty.")

    if len(audio_bytes) > settings.max_upload_bytes:
        logger.warning("Rejected oversized audio upload: size=%d", len(audio_bytes))
        raise HTTPException(
            status_code=413,
            detail="Audio file is too large. Keep recordings under 25 MB.",
        )

    try:
        turn = pipeline.run_turn(audio_bytes, audio.filename or "recording.webm")
    except RuntimeError as exc:
        logger.exception("Voice pipeline configuration error.")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Voice pipeline provider call failed.")
        raise HTTPException(
            status_code=502,
            detail="Voice pipeline failed while calling the AI provider.",
        ) from exc

    return Response(
        content=turn.audio,
        media_type="audio/mpeg",
        headers={
            "X-Transcript": quote(turn.transcript),
            "X-Reply": quote(turn.reply),
        },
    )
