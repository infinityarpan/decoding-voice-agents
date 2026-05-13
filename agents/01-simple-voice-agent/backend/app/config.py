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
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )
    max_upload_bytes: int = 25 * 1024 * 1024
    transcription_model: str = "gpt-4o-mini-transcribe"
    response_model: str = "gpt-4o-mini"
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "coral"


settings = Settings()

logger.debug("Loaded backend settings.")
