# 01 Simple Voice Agent

This is the simplest request-response voice agent:

```text
Frontend: user speaks -> browser records audio -> send full recording
Backend: receive audio -> STT -> LLM reply -> TTS -> return audio
Frontend: play returned audio
```

It is intentionally not realtime and does not upload chunks. Later folders can add those patterns without making this first lesson harder to read.

## Project Layout

```text
frontend/   React + Vite app that records and plays audio
backend/    FastAPI app that talks to OpenAI
```

## Backend Setup

```powershell
cd agents/01-simple-voice-agent/backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
Copy-Item .env.example .env
```

Edit `.env` and set:

```text
OPENAI_API_KEY=your_api_key_here
```

Run the API:

```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## Frontend Setup

```powershell
cd agents/01-simple-voice-agent/frontend
npm install
npm run dev
```

Open the Vite URL, allow microphone access, record a short message, and play the AI-generated audio reply.

## API Contract

`POST /api/voice/simple-turn`

- Request: `multipart/form-data` with an `audio` field.
- Response: `audio/mpeg`.
- Metadata headers:
  - `X-Transcript`: URL-encoded transcript.
  - `X-Reply`: URL-encoded assistant reply.

The OpenAI API key stays on the backend. The frontend only calls the FastAPI endpoint.

## Model Defaults

- STT: `gpt-4o-mini-transcribe`
- LLM: `gpt-4o-mini` through the Responses API
- TTS: `gpt-4o-mini-tts` with the `coral` voice
