import React from "react";
import ReactDOM from "react-dom/client";
import { Cable, PlugZap, RotateCcw } from "lucide-react";

import "./styles.css";

type ConnectionStatus = "disconnected" | "connecting" | "connected" | "error";
type TurnStatus = "idle" | "listening" | "recording" | "processing" | "playing" | "error";

type ServerEvent =
  | { type: "session.ready" }
  | { type: "audio.received"; chunks: number; bytes: number }
  | { type: "transcript.delta"; text: string }
  | { type: "transcript.final"; text: string }
  | { type: "assistant.delta"; text: string }
  | { type: "assistant.final"; text: string }
  | { type: "audio.start"; mimeType: string }
  | { type: "audio.end" }
  | { type: "turn.complete" }
  | { type: "error"; message: string };

const WS_BASE_URL = import.meta.env.VITE_WS_BASE_URL ?? "ws://127.0.0.1:8001";
const TARGET_SAMPLE_RATE = 24000;
const VAD_START_THRESHOLD = 0.025;
const VAD_END_THRESHOLD = 0.015;
const VAD_SILENCE_MS = 1200;

function App() {
  const [connectionStatus, setConnectionStatus] =
    React.useState<ConnectionStatus>("disconnected");
  const [turnStatus, setTurnStatus] = React.useState<TurnStatus>("idle");
  const [error, setError] = React.useState("");
  const [sentChunks, setSentChunks] = React.useState(0);
  const [receivedAudioChunks, setReceivedAudioChunks] = React.useState(0);
  const [receivedBytes, setReceivedBytes] = React.useState(0);
  const [transcript, setTranscript] = React.useState("");
  const [assistantText, setAssistantText] = React.useState("");
  const [audioUrl, setAudioUrl] = React.useState("");

  const socketRef = React.useRef<WebSocket | null>(null);
  const streamRef = React.useRef<MediaStream | null>(null);
  const audioContextRef = React.useRef<AudioContext | null>(null);
  const mediaSourceNodeRef = React.useRef<MediaStreamAudioSourceNode | null>(null);
  const processorRef = React.useRef<ScriptProcessorNode | null>(null);
  const playerRef = React.useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = React.useRef("");
  const mediaSourceRef = React.useRef<MediaSource | null>(null);
  const sourceBufferRef = React.useRef<SourceBuffer | null>(null);
  const pendingAudioChunksRef = React.useRef<ArrayBuffer[]>([]);
  const streamEndedRef = React.useRef(false);
  const turnOpenRef = React.useRef(false);
  const silenceStartedAtRef = React.useRef<number | null>(null);
  const shouldResumeListeningRef = React.useRef(false);

  React.useEffect(() => {
    return () => {
      cleanupStream();
      socketRef.current?.close();
      if (audioUrlRef.current) {
        URL.revokeObjectURL(audioUrlRef.current);
      }
      endMediaSource();
    };
  }, []);

  const cleanupStream = () => {
    processorRef.current?.disconnect();
    mediaSourceNodeRef.current?.disconnect();
    void audioContextRef.current?.close();
    processorRef.current = null;
    mediaSourceNodeRef.current = null;
    audioContextRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  };

  const connect = () => {
    if (socketRef.current?.readyState === WebSocket.OPEN) {
      return;
    }

    setConnectionStatus("connecting");
    setError("");

    const socket = new WebSocket(`${WS_BASE_URL}/ws/voice/stream-turn`);
    socket.binaryType = "arraybuffer";

    socket.onopen = () => {
      setConnectionStatus("connected");
      void startListening();
    };

    socket.onmessage = async (event) => {
      if (typeof event.data === "string") {
        handleServerEvent(JSON.parse(event.data) as ServerEvent);
        return;
      }

      const chunk =
        event.data instanceof ArrayBuffer
          ? event.data
          : await (event.data as Blob).arrayBuffer();
      appendAudioChunk(chunk);
      setReceivedAudioChunks((count) => count + 1);
    };

    socket.onerror = () => {
      setConnectionStatus("error");
      setTurnStatus("error");
      setError("WebSocket connection failed.");
    };

    socket.onclose = () => {
      setConnectionStatus("disconnected");
      setTurnStatus((current) =>
        current === "listening" || current === "recording" ? "idle" : current,
      );
      cleanupStream();
    };

    socketRef.current = socket;
  };

  const disconnect = () => {
    shouldResumeListeningRef.current = false;
    stopListening();
    socketRef.current?.close();
    socketRef.current = null;
    setConnectionStatus("disconnected");
  };

  const clearTurnOutput = () => {
    setError("");
    setSentChunks(0);
    setReceivedAudioChunks(0);
    setReceivedBytes(0);
    setTranscript("");
    setAssistantText("");
    pendingAudioChunksRef.current = [];
    streamEndedRef.current = false;
    turnOpenRef.current = false;
    silenceStartedAtRef.current = null;
    endMediaSource();
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = "";
      setAudioUrl("");
    }
  };

  const resetTurn = () => {
    clearTurnOutput();
    shouldResumeListeningRef.current = false;
    turnOpenRef.current = false;
    silenceStartedAtRef.current = null;
    setTurnStatus("idle");
  };

  const startListening = async (clearOutput = true) => {
    const socket = socketRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      setError("Connect before listening.");
      return;
    }

    cleanupStream();
    if (clearOutput) {
      resetTurn();
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      const audioContext = new AudioContext();
      const mediaSourceNode = audioContext.createMediaStreamSource(stream);
      const processor = audioContext.createScriptProcessor(4096, 1, 1);

      audioContextRef.current = audioContext;
      mediaSourceNodeRef.current = mediaSourceNode;
      processorRef.current = processor;

      processor.onaudioprocess = (event) => {
        if (socket.readyState === WebSocket.OPEN) {
          handleVadAudioFrame(event.inputBuffer.getChannelData(0), audioContext.sampleRate);
        }
      };

      mediaSourceNode.connect(processor);
      processor.connect(audioContext.destination);
      setTurnStatus("listening");
    } catch {
      setTurnStatus("error");
      setError("Microphone permission was denied or no input device was found.");
    }
  };

  const stopListening = () => {
    if (turnStatus === "listening" || turnStatus === "recording") {
      const hadOpenTurn = turnOpenRef.current;
      endSpeechTurn();
      cleanupStream();
      setTurnStatus(hadOpenTurn ? "processing" : "idle");
    }
  };

  const handleVadAudioFrame = (samples: Float32Array, sourceSampleRate: number) => {
    const socket = socketRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      return;
    }

    const volume = calculateRms(samples);
    const now = performance.now();

    if (!turnOpenRef.current) {
      if (volume < VAD_START_THRESHOLD) {
        return;
      }

      startSpeechTurn();
    }

    const pcm = floatTo16BitPcm(samples, sourceSampleRate, TARGET_SAMPLE_RATE);
    socket.send(pcm);
    setSentChunks((count) => count + 1);

    if (volume >= VAD_END_THRESHOLD) {
      silenceStartedAtRef.current = null;
      return;
    }

    silenceStartedAtRef.current ??= now;
    if (now - silenceStartedAtRef.current >= VAD_SILENCE_MS) {
      shouldResumeListeningRef.current = true;
      endSpeechTurn();
      cleanupStream();
      setTurnStatus("processing");
    }
  };

  const startSpeechTurn = () => {
    if (turnOpenRef.current || socketRef.current?.readyState !== WebSocket.OPEN) {
      return;
    }

    clearTurnOutput();
    socketRef.current.send(
      JSON.stringify({
        type: "turn.start",
        audioFormat: "pcm16",
        sampleRate: TARGET_SAMPLE_RATE,
      }),
    );
    turnOpenRef.current = true;
    silenceStartedAtRef.current = null;
    setTurnStatus("recording");
  };

  const endSpeechTurn = () => {
    if (!turnOpenRef.current || socketRef.current?.readyState !== WebSocket.OPEN) {
      return;
    }

    socketRef.current.send(JSON.stringify({ type: "turn.end" }));
    turnOpenRef.current = false;
    silenceStartedAtRef.current = null;
  };

  const handleServerEvent = (event: ServerEvent) => {
    switch (event.type) {
      case "session.ready":
        setConnectionStatus("connected");
        return;
      case "audio.received":
        setReceivedBytes(event.bytes);
        return;
      case "transcript.delta":
        setTranscript((text) => `${text}${event.text}`);
        return;
      case "transcript.final":
        setTranscript(event.text);
        return;
      case "assistant.delta":
        setAssistantText((text) => `${text}${event.text}`);
        return;
      case "assistant.final":
        setAssistantText(event.text);
        return;
      case "audio.start":
        pendingAudioChunksRef.current = [];
        streamEndedRef.current = false;
        setReceivedAudioChunks(0);
        startProgressivePlayback();
        return;
      case "audio.end": {
        streamEndedRef.current = true;
        finalizeProgressivePlayback();
        return;
      }
      case "turn.complete":
        setTurnStatus((current) => {
          if (current === "playing" || current === "listening" || current === "recording") {
            return current;
          }
          resumeListeningAfterTurn();
          return "idle";
        });
        return;
      case "error":
        setTurnStatus("error");
        setError(event.message);
        return;
    }
  };

  const startProgressivePlayback = () => {
    if (!playerRef.current) {
      return;
    }

    if (
      typeof MediaSource === "undefined" ||
      !MediaSource.isTypeSupported("audio/mpeg")
    ) {
      setTurnStatus("error");
      setError("This browser does not support MediaSource MP3 playback.");
      return;
    }

    endMediaSource();
    pendingAudioChunksRef.current = [];
    streamEndedRef.current = false;

    const mediaSource = new MediaSource();
    mediaSourceRef.current = mediaSource;
    const url = URL.createObjectURL(mediaSource);

    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
    }

    audioUrlRef.current = url;
    setAudioUrl(url);
    playerRef.current.src = url;

    mediaSource.addEventListener(
      "sourceopen",
      () => {
        if (mediaSource.readyState !== "open") {
          return;
        }

        const sourceBuffer = mediaSource.addSourceBuffer("audio/mpeg");
        sourceBuffer.mode = "sequence";
        sourceBufferRef.current = sourceBuffer;
        sourceBuffer.addEventListener("updateend", () => {
          flushPendingAudio();
          finalizeProgressivePlayback();
        });
        flushPendingAudio();
        void beginPlayback();
      },
      { once: true },
    );
  };

  const appendAudioChunk = (chunk: ArrayBuffer) => {
    pendingAudioChunksRef.current.push(chunk);
    flushPendingAudio();
  };

  const flushPendingAudio = () => {
    const sourceBuffer = sourceBufferRef.current;
    const mediaSource = mediaSourceRef.current;

    if (
      !sourceBuffer ||
      !mediaSource ||
      mediaSource.readyState !== "open" ||
      sourceBuffer.updating ||
      pendingAudioChunksRef.current.length === 0
    ) {
      return;
    }

    const chunk = pendingAudioChunksRef.current.shift();
    if (chunk) {
      sourceBuffer.appendBuffer(chunk);
    }
  };

  const finalizeProgressivePlayback = () => {
    const mediaSource = mediaSourceRef.current;
    const sourceBuffer = sourceBufferRef.current;

    if (!streamEndedRef.current) {
      return;
    }

    if (
      mediaSource &&
      sourceBuffer &&
      mediaSource.readyState === "open" &&
      !sourceBuffer.updating &&
      pendingAudioChunksRef.current.length === 0
    ) {
      mediaSource.endOfStream();
    }
  };

  const beginPlayback = async () => {
    if (!playerRef.current) {
      return;
    }

    setTurnStatus("playing");
    await playerRef.current.play().catch(() => {
      setTurnStatus("idle");
      resumeListeningAfterTurn();
    });
  };

  const resumeListeningAfterTurn = () => {
    if (
      shouldResumeListeningRef.current &&
      socketRef.current?.readyState === WebSocket.OPEN
    ) {
      shouldResumeListeningRef.current = false;
      void startListening(false);
    }
  };

  const endMediaSource = () => {
    const mediaSource = mediaSourceRef.current;
    const sourceBuffer = sourceBufferRef.current;

    if (mediaSource?.readyState === "open" && sourceBuffer && !sourceBuffer.updating) {
      mediaSource.endOfStream();
    }

    mediaSourceRef.current = null;
    sourceBufferRef.current = null;
  };

  const connected = connectionStatus === "connected";
  const listening = turnStatus === "listening" || turnStatus === "recording";

  return (
    <main className="app-shell">
      <section className="voice-panel" aria-labelledby="page-title">
        <div className="header-row">
          <div>
            <p className="eyebrow">02 / WebSocket chunks + streaming response</p>
            <h1 id="page-title">Streaming Voice Agent</h1>
          </div>
          <div className={`status-pill ${connectionStatus}`}>
            <Cable size={16} aria-hidden="true" />
            {connectionStatus}
          </div>
        </div>

        <div className="controls" aria-label="Streaming voice controls">
          {!connected ? (
            <button className="primary" onClick={connect}>
              <PlugZap size={20} aria-hidden="true" />
              Connect Mic
            </button>
          ) : (
            <button onClick={disconnect} disabled={turnStatus === "processing"}>
              <PlugZap size={20} aria-hidden="true" />
              Disconnect Mic
            </button>
          )}

          <button className="icon-button" onClick={resetTurn} disabled={listening} title="Reset">
            <RotateCcw size={20} aria-hidden="true" />
          </button>
        </div>

        {error ? <p className="error">{error}</p> : null}

        <div className="metrics-grid" aria-label="Streaming metrics">
          <div>
            <span>Turn</span>
            <strong>{turnStatus}</strong>
          </div>
          <div>
            <span>Sent chunks</span>
            <strong>{sentChunks}</strong>
          </div>
          <div>
            <span>Received chunks</span>
            <strong>{receivedAudioChunks}</strong>
          </div>
          <div>
            <span>Playback</span>
            <strong>Progressive</strong>
          </div>
          <div>
            <span>Uploaded</span>
            <strong>{formatBytes(receivedBytes)}</strong>
          </div>
        </div>

        <div className="result-grid">
          <article className="result-block">
            <h2>Transcript</h2>
            <p>{transcript || "Transcript appears when speech is detected."}</p>
          </article>

          <article className="result-block">
            <h2>Assistant Stream</h2>
            <p>{assistantText || "Assistant text deltas will stream here."}</p>
          </article>
        </div>

        <audio
          ref={playerRef}
          src={audioUrl}
          onEnded={() => {
            setTurnStatus("idle");
            resumeListeningAfterTurn();
          }}
          onPause={() => setTurnStatus((current) => (current === "playing" ? "idle" : current))}
        />

        <footer>
          <span>Input audio: PCM16 at {TARGET_SAMPLE_RATE / 1000} kHz</span>
          <span>Browser VAD: {VAD_SILENCE_MS} ms silence</span>
          <span>WebSocket: {WS_BASE_URL}</span>
        </footer>
      </section>
    </main>
  );
}

function formatBytes(bytes: number) {
  if (!bytes) {
    return "0 KB";
  }

  if (bytes < 1024 * 1024) {
    return `${Math.round(bytes / 1024)} KB`;
  }

  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function calculateRms(samples: Float32Array) {
  let sum = 0;

  for (const sample of samples) {
    sum += sample * sample;
  }

  return Math.sqrt(sum / samples.length);
}

function floatTo16BitPcm(
  input: Float32Array,
  sourceSampleRate: number,
  targetSampleRate: number,
) {
  const sampleRateRatio = sourceSampleRate / targetSampleRate;
  const outputLength = Math.floor(input.length / sampleRateRatio);
  const output = new Int16Array(outputLength);

  for (let i = 0; i < outputLength; i += 1) {
    const sourceIndex = Math.floor(i * sampleRateRatio);
    const sample = Math.max(-1, Math.min(1, input[sourceIndex]));
    output[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }

  return output.buffer;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
