# 02 Streaming Voice Agent

This lesson adds WebSocket transport and streaming response output:

```text
Frontend: Connect Mic -> browser VAD -> PCM microphone chunks -> WebSocket -> backend
Backend: streaming STT -> streaming LLM -> streaming TTS
Frontend: receive text deltas and audio chunks -> play response
```

This is not a true speech-to-speech agent yet. It keeps STT, LLM, and TTS as visible learning steps. STT receives microphone chunks during the turn and uses server VAD to commit natural speech segments as the user pauses.

## Project Layout

```text
frontend/   React + Vite app where Connect Mic manages mic capture and browser VAD
backend/    FastAPI app with a WebSocket voice endpoint
```

## Backend Setup

```powershell
cd agents/02-streaming-voice-agent/backend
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
uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

## Frontend Setup

```powershell
cd agents/02-streaming-voice-agent/frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5174
```

Open the Vite URL and click Connect Mic. The browser opens the mic, waits for speech, starts a turn automatically, and ends it after about 1.2 seconds of silence.

## WebSocket Contract

`/ws/voice/stream-turn`

Client text messages:

- `{"type":"turn.start","audioFormat":"pcm16","sampleRate":24000}`
- `{"type":"turn.end"}`

Client binary messages:

- Raw PCM16 microphone chunks at 24 kHz.

Server text messages:

- `{"type":"session.ready"}`
- `{"type":"audio.received","chunks":number,"bytes":number}`
- `{"type":"transcript.delta","text":string}`
- `{"type":"transcript.final","text":string}`
- `{"type":"assistant.delta","text":string}`
- `{"type":"assistant.final","text":string}`
- `{"type":"audio.start","mimeType":"audio/mpeg"}`
- `{"type":"audio.end"}`
- `{"type":"turn.complete"}`
- `{"type":"error","message":string}`

Server binary messages:

- MP3 chunks streamed from TTS.

## Model Defaults

- STT: `gpt-4o-mini-transcribe`
- LLM: `gpt-4o-mini` through the streaming Responses API
- TTS: `gpt-4o-mini-tts` with the `coral` voice
- Turn detection: Realtime STT `server_vad` with a 500 ms silence window
- Browser VAD: simple RMS threshold with a 1.2 second silence window
