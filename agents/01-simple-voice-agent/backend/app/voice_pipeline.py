from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

from openai import OpenAI

from .config import settings
from .logging_config import get_logger


logger = get_logger(__name__)


@dataclass(frozen=True)
class VoiceTurn:
    transcript: str
    reply: str
    audio: bytes


class OpenAIVoicePipeline:
    def __init__(self, api_key: str) -> None:
        self.client = OpenAI(api_key=api_key)

    def run_turn(
        self,
        audio_bytes: bytes,
        filename: str,
    ) -> VoiceTurn:
        logger.info("Starting voice turn for %s (%d bytes).", filename, len(audio_bytes))
        transcript = self._transcribe(audio_bytes, filename)
        reply = self._reply(transcript)
        audio = self._speak(reply)
        logger.info("Completed voice turn for %s.", filename)
        return VoiceTurn(transcript=transcript, reply=reply, audio=audio)

    def _transcribe(self, audio_bytes: bytes, filename: str) -> str:
        logger.debug("Calling transcription model %s.", settings.transcription_model)
        audio_file = BytesIO(audio_bytes)
        audio_file.name = filename or "recording.webm"

        transcription = self.client.audio.transcriptions.create(
            model=settings.transcription_model,
            file=audio_file,
        )

        text = getattr(transcription, "text", "")
        return text.strip()

    def _reply(self, transcript: str) -> str:
        logger.debug("Calling response model %s.", settings.response_model)
        response = self.client.responses.create(
            model=settings.response_model,
            instructions=(
                "You are a concise, friendly voice assistant for a learning demo. "
                "Answer naturally in one or two short sentences."
            ),
            input=transcript,
        )

        text = getattr(response, "output_text", "")
        if text:
            return text.strip()

        return "I heard you, but I could not generate a clear reply."

    def _speak(self, reply: str) -> bytes:
        logger.debug("Calling TTS model %s with voice %s.", settings.tts_model, settings.tts_voice)
        speech = self.client.audio.speech.create(
            model=settings.tts_model,
            voice=settings.tts_voice,
            input=reply,
            response_format="mp3",
            instructions="Speak clearly, warmly, and at a relaxed pace.",
        )

        if hasattr(speech, "read"):
            return speech.read()
        if hasattr(speech, "content"):
            return speech.content
        return bytes(speech)


def get_voice_pipeline() -> OpenAIVoicePipeline:
    if not settings.openai_api_key:
        logger.error("OPENAI_API_KEY is not configured.")
        raise RuntimeError("OPENAI_API_KEY is not configured.")
    return OpenAIVoicePipeline(api_key=settings.openai_api_key)
