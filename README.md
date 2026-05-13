# Decoding Voice Agents

A learning repo for building voice AI agents one pattern at a time. Each agent lives in its own folder so the code, setup, and concepts stay encapsulated.

## Agents

1. [Simple Voice Agent](agents/01-simple-voice-agent/README.md)
   - Browser records one full audio clip.
   - Backend runs speech-to-text, text generation, and text-to-speech.
   - Browser plays the returned audio.
2. [Streaming Voice Agent](agents/02-streaming-voice-agent/README.md)
   - Connect Mic manages microphone capture and browser VAD.
   - Browser streams PCM microphone chunks over WebSocket.
   - Backend streams STT transcript deltas, LLM text, and TTS audio.
   - Browser displays text deltas and plays returned audio chunks.

Future examples can build on this with chunked uploads, realtime speech-to-speech, tool use, memory, and multi-agent workflows.
