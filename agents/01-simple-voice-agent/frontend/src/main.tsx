import React from "react";
import ReactDOM from "react-dom/client";
import { Mic, Play, Square, RotateCcw } from "lucide-react";

import "./styles.css";

type Status = "idle" | "recording" | "uploading" | "processing" | "playing" | "error";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";

function App() {
  const [status, setStatus] = React.useState<Status>("idle");
  const [error, setError] = React.useState("");
  const [transcript, setTranscript] = React.useState("");
  const [reply, setReply] = React.useState("");
  const [audioUrl, setAudioUrl] = React.useState("");
  const [recordedSize, setRecordedSize] = React.useState(0);
  const recorderRef = React.useRef<MediaRecorder | null>(null);
  const chunksRef = React.useRef<Blob[]>([]);
  const streamRef = React.useRef<MediaStream | null>(null);
  const playerRef = React.useRef<HTMLAudioElement | null>(null);

  React.useEffect(() => {
    return () => {
      cleanupStream();
      if (audioUrl) {
        URL.revokeObjectURL(audioUrl);
      }
    };
  }, [audioUrl]);

  const cleanupStream = () => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  };

  const reset = () => {
    setStatus("idle");
    setError("");
    setTranscript("");
    setReply("");
    setRecordedSize(0);
    if (audioUrl) {
      URL.revokeObjectURL(audioUrl);
      setAudioUrl("");
    }
  };

  const startRecording = async () => {
    reset();

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      const mimeType = MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : "";
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);

      chunksRef.current = [];
      recorderRef.current = recorder;

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          chunksRef.current.push(event.data);
        }
      };

      recorder.onstop = () => {
        const audioBlob = new Blob(chunksRef.current, {
          type: recorder.mimeType || "audio/webm",
        });
        setRecordedSize(audioBlob.size);
        cleanupStream();
        void sendAudio(audioBlob);
      };

      recorder.start();
      setStatus("recording");
    } catch {
      setStatus("error");
      setError("Microphone permission was denied or no input device was found.");
    }
  };

  const stopRecording = () => {
    if (recorderRef.current?.state === "recording") {
      recorderRef.current.stop();
      setStatus("uploading");
    }
  };

  const sendAudio = async (audioBlob: Blob) => {
    setStatus("processing");
    setError("");

    const formData = new FormData();
    formData.append("audio", audioBlob, "recording.webm");

    try {
      const response = await fetch(`${API_BASE_URL}/api/voice/simple-turn`, {
        method: "POST",
        body: formData,
      });

      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail ?? "The voice request failed.");
      }

      const audio = await response.blob();
      const nextAudioUrl = URL.createObjectURL(audio);

      if (audioUrl) {
        URL.revokeObjectURL(audioUrl);
      }

      setTranscript(decodeHeader(response.headers.get("X-Transcript")));
      setReply(decodeHeader(response.headers.get("X-Reply")));
      setAudioUrl(nextAudioUrl);
      setStatus("idle");
    } catch (caught) {
      setStatus("error");
      setError(caught instanceof Error ? caught.message : "Something went wrong.");
    }
  };

  const playReply = async () => {
    if (!playerRef.current || !audioUrl) {
      return;
    }

    setStatus("playing");
    playerRef.current.currentTime = 0;
    await playerRef.current.play();
  };

  const isBusy = status === "uploading" || status === "processing";
  const statusLabel = getStatusLabel(status);

  return (
    <main className="app-shell">
      <section className="voice-panel" aria-labelledby="page-title">
        <div className="header-row">
          <div>
            <p className="eyebrow">01 / Full recording voice agent</p>
            <h1 id="page-title">Simple Voice Agent</h1>
          </div>
          <span className={`status-pill ${status}`}>{statusLabel}</span>
        </div>

        <div className="meter" aria-hidden="true">
          <span className={status === "recording" ? "active" : ""} />
          <span className={status === "processing" ? "active" : ""} />
          <span className={status === "playing" ? "active" : ""} />
        </div>

        <div className="controls" aria-label="Voice controls">
          {status !== "recording" ? (
            <button className="primary" onClick={startRecording} disabled={isBusy}>
              <Mic size={20} aria-hidden="true" />
              Record
            </button>
          ) : (
            <button className="danger" onClick={stopRecording}>
              <Square size={20} aria-hidden="true" />
              Stop
            </button>
          )}

          <button onClick={playReply} disabled={!audioUrl || status === "recording" || isBusy}>
            <Play size={20} aria-hidden="true" />
            Play Reply
          </button>

          <button className="icon-button" onClick={reset} disabled={status === "recording" || isBusy} title="Reset">
            <RotateCcw size={20} aria-hidden="true" />
          </button>
        </div>

        <audio
          ref={playerRef}
          src={audioUrl}
          onEnded={() => setStatus("idle")}
          onPause={() => setStatus((current) => (current === "playing" ? "idle" : current))}
        />

        {error ? <p className="error">{error}</p> : null}

        <div className="result-grid">
          <article className="result-block">
            <h2>Transcript</h2>
            <p>{transcript || "Your spoken words will appear here after recording."}</p>
          </article>

          <article className="result-block">
            <h2>Assistant Reply</h2>
            <p>{reply || "The AI reply text will appear here before playback."}</p>
          </article>
        </div>

        <footer>
          <span>Audio: {formatBytes(recordedSize)}</span>
          <span>Backend: {API_BASE_URL}</span>
        </footer>
      </section>
    </main>
  );
}

function decodeHeader(value: string | null) {
  if (!value) {
    return "";
  }

  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function getStatusLabel(status: Status) {
  const labels: Record<Status, string> = {
    idle: "Ready",
    recording: "Recording",
    uploading: "Uploading",
    processing: "Thinking",
    playing: "Playing",
    error: "Needs attention",
  };

  return labels[status];
}

function formatBytes(bytes: number) {
  if (!bytes) {
    return "none yet";
  }

  if (bytes < 1024 * 1024) {
    return `${Math.round(bytes / 1024)} KB`;
  }

  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
