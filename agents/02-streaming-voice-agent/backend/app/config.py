import os
from dataclasses import dataclass

from dotenv import load_dotenv

from .logging_config import get_logger


load_dotenv()

logger = get_logger(__name__)


@dataclass(frozen=True)
class Settings:
    openai_api_key: str | None = os.getenv("OPENAI_API_KEY")
    allowed_origins: tuple[str, ...] = (
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    )
    max_upload_bytes: int = 25 * 1024 * 1024
    transcription_model: str = "gpt-4o-mini-transcribe"
    response_model: str = "gpt-4o-mini"
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "coral"
    input_sample_rate: int = 24_000
    vad_threshold: float = 0.5
    vad_prefix_padding_ms: int = 300
    vad_silence_duration_ms: int = 500
    tts_audio_chunk_bytes: int = 16 * 1024


settings = Settings()

logger.debug("Loaded streaming backend settings.")
