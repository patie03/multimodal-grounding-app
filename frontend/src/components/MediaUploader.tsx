"use client";

import { useEffect, useRef, useState } from "react";
import { Loader2, Mic, Send, Square, Trash2, Upload, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { useObjectUrl } from "@/lib/useObjectUrl";

const MAX_IMAGE_MB = 15;
const MAX_RECORD_SECONDS = 60;
const ACCEPTED = ["image/png", "image/jpeg", "image/webp"];

type Props = {
  imageFile: File | null;
  onImage: (file: File | null) => void;
  audio: Blob | null;
  onAudio: (blob: Blob | null) => void;
  query: string;
  onQuery: (q: string) => void;
  onSubmit: () => void;
  onCancel: () => void;
  busy: boolean;
};

function pickMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  return ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"].find((t) =>
    MediaRecorder.isTypeSupported(t),
  );
}

export default function MediaUploader(props: Props) {
  const { imageFile, onImage, audio, onAudio, query, onQuery, onSubmit, onCancel, busy } = props;
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [levels, setLevels] = useState<number[]>(Array(24).fill(0.05));
  const inputRef = useRef<HTMLInputElement>(null);

  // Everything the recorder owns, so it can always be released (mic light off, no leaks).
  const rec = useRef<{
    recorder?: MediaRecorder;
    stream?: MediaStream;
    ctx?: AudioContext;
    raf?: number;
    timer?: ReturnType<typeof setInterval>;
    chunks: Blob[];
  }>({ chunks: [] });

  const release = () => {
    const r = rec.current;
    if (r.raf) cancelAnimationFrame(r.raf);
    if (r.timer) clearInterval(r.timer);
    r.stream?.getTracks().forEach((t) => t.stop());
    r.ctx?.close().catch(() => {});
    rec.current = { chunks: [] };
  };
  useEffect(() => release, []);

  const audioUrl = useObjectUrl(audio);

  const acceptFile = (file: File | undefined) => {
    setError(null);
    if (!file) return;
    if (!ACCEPTED.includes(file.type)) return setError("Please use a PNG, JPEG or WEBP image.");
    if (file.size > MAX_IMAGE_MB * 1024 * 1024) return setError(`Image must be under ${MAX_IMAGE_MB} MB.`);
    onImage(file);
  };

  const startRecording = async () => {
    setError(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      return setError("This browser can't record audio. Type your request instead.");
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = pickMimeType();
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      const ctx = new AudioContext();
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 64;
      ctx.createMediaStreamSource(stream).connect(analyser);
      const bins = new Uint8Array(analyser.frequencyBinCount);

      rec.current = { recorder, stream, ctx, chunks: [] };
      recorder.ondataavailable = (e) => e.data.size && rec.current.chunks.push(e.data);
      recorder.onstop = () => {
        const blob = new Blob(rec.current.chunks, { type: recorder.mimeType || "audio/webm" });
        release();
        setRecording(false);
        onAudio(blob.size ? blob : null);
      };
      recorder.start(250);

      const draw = () => {
        analyser.getByteFrequencyData(bins);
        setLevels(Array.from(bins.slice(0, 24), (v) => Math.max(v / 255, 0.05)));
        rec.current.raf = requestAnimationFrame(draw);
      };
      draw();
      setSeconds(0);
      const started = Date.now();
      rec.current.timer = setInterval(() => {
        const s = Math.floor((Date.now() - started) / 1000);
        setSeconds(s);
        if (s >= MAX_RECORD_SECONDS) recorder.stop();
      }, 250);
      setRecording(true);
      onAudio(null);
    } catch {
      release();
      setError("Microphone permission was denied.");
    }
  };

  const stopRecording = () => {
    if (rec.current.recorder?.state === "recording") rec.current.recorder.stop();
  };

  const canSubmit = !!imageFile && !busy && !recording;
  const mmss = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

  return (
    <div className="space-y-4">
      <div
        role="button"
        tabIndex={0}
        data-testid="dropzone"
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && inputRef.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          acceptFile(e.dataTransfer.files[0]);
        }}
        className={cn(
          "flex cursor-pointer items-center gap-3 rounded-2xl border-2 border-dashed px-4 py-5 transition",
          dragging ? "border-sky-400 bg-sky-500/10" : "border-slate-700 hover:border-slate-500 hover:bg-slate-900",
        )}
      >
        <Upload className="h-6 w-6 shrink-0 text-sky-400" />
        <div className="min-w-0 text-sm">
          <p className="font-medium text-slate-200">
            {imageFile ? imageFile.name : "Drop an image here, or click to choose"}
          </p>
          <p className="text-slate-500">PNG, JPEG or WEBP · up to {MAX_IMAGE_MB} MB</p>
        </div>
        {imageFile && (
          <button
            type="button"
            aria-label="Remove image"
            onClick={(e) => {
              e.stopPropagation();
              onImage(null);
            }}
            className="ml-auto rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        )}
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPTED.join(",")}
          className="hidden"
          data-testid="file-input"
          onChange={(e) => {
            acceptFile(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </div>

      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={recording ? stopRecording : startRecording}
            disabled={busy}
            data-testid="mic-button"
            className={cn(
              "flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition disabled:opacity-40",
              recording ? "animate-pulse bg-red-500 text-white" : "bg-slate-800 text-sky-300 hover:bg-slate-700",
            )}
            aria-label={recording ? "Stop recording" : "Record a voice question"}
          >
            {recording ? <Square className="h-4 w-4" /> : <Mic className="h-5 w-5" />}
          </button>
          {recording ? (
            <div className="flex flex-1 items-center gap-3">
              <div className="flex h-8 flex-1 items-center gap-[3px]" aria-hidden>
                {levels.map((l, i) => (
                  <span key={i} className="w-1 rounded-full bg-red-400" style={{ height: `${l * 100}%` }} />
                ))}
              </div>
              <span className="font-mono text-sm text-red-300">{mmss}</span>
            </div>
          ) : audioUrl ? (
            <div className="flex flex-1 items-center gap-2">
              <audio src={audioUrl} controls className="h-9 flex-1" />
              <button
                type="button"
                aria-label="Delete recording"
                onClick={() => onAudio(null)}
                className="rounded-lg p-2 text-slate-400 hover:bg-slate-800 hover:text-white"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          ) : (
            <p className="text-sm text-slate-400">Tap the mic and describe what to look for</p>
          )}
        </div>
      </div>

      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (canSubmit) onSubmit();
        }}
      >
        <input
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          maxLength={2000}
          placeholder="…or type a request, e.g. “Highlight cracks and rate severity”"
          data-testid="query-input"
          className="min-w-0 flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
        />
        {busy ? (
          <button
            type="button"
            onClick={onCancel}
            className="flex items-center gap-2 rounded-xl bg-slate-700 px-4 text-sm font-semibold text-white hover:bg-slate-600"
          >
            <Loader2 className="h-4 w-4 animate-spin" /> Stop
          </button>
        ) : (
          <button
            type="submit"
            disabled={!canSubmit}
            data-testid="analyze-button"
            className="flex items-center gap-2 rounded-xl bg-sky-500 px-4 text-sm font-semibold text-white transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Send className="h-4 w-4" /> Analyze
          </button>
        )}
      </form>
      {error && <p className="text-sm text-red-400">{error}</p>}
    </div>
  );
}
