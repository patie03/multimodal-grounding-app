"use client";

import { useEffect, useRef, useState } from "react";
import { Eye, EyeOff, ScanSearch } from "lucide-react";
import GroundingCanvas from "@/components/GroundingCanvas";
import MediaUploader from "@/components/MediaUploader";
import StreamingConsole from "@/components/StreamingConsole";
import { useObjectUrl } from "@/lib/useObjectUrl";
import { streamAnalysis, type BoxEvent, type Telemetry } from "@/lib/sse_client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

type Health = "checking" | "online" | "no-key" | "offline";

export default function Home() {
  const [imageFile, setImageFile] = useState<File | null>(null);
  const [audio, setAudio] = useState<Blob | null>(null);
  const [query, setQuery] = useState("");

  const [text, setText] = useState("");
  const [transcript, setTranscript] = useState<string | null>(null);
  const [boxes, setBoxes] = useState<BoxEvent[]>([]);
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [showBoxes, setShowBoxes] = useState(true);
  const [hoveredId, setHoveredId] = useState<number | null>(null);
  const [health, setHealth] = useState<Health>("checking");
  const abortRef = useRef<AbortController | null>(null);

  const imageUrl = useObjectUrl(imageFile); // revoked when replaced (no blob leaks)

  // Abort any in-flight stream if the page unmounts.
  useEffect(() => () => abortRef.current?.abort(), []);

  // Free-tier backends sleep; show whether it's awake.
  useEffect(() => {
    const ctrl = new AbortController();
    fetch(`${API_URL}/health`, { signal: ctrl.signal })
      .then((r) => r.json())
      .then((h) => setHealth(h.llm_configured ? "online" : "no-key"))
      .catch(() => !ctrl.signal.aborted && setHealth("offline"));
    return () => ctrl.abort();
  }, []);

  const resetResults = () => {
    setText("");
    setTranscript(null);
    setBoxes([]);
    setTelemetry(null);
    setError(null);
    setHoveredId(null);
  };

  const analyze = async () => {
    if (!imageFile) return;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    resetResults();
    setBusy(true);

    const form = new FormData();
    form.append("image", imageFile);
    if (audio) {
      const ext = audio.type.includes("mp4") ? "m4a" : audio.type.includes("ogg") ? "ogg" : "webm";
      form.append("audio", audio, `recording.${ext}`);
    }
    if (query.trim()) form.append("query", query.trim());

    try {
      await streamAnalysis(
        `${API_URL}/api/analyze`,
        form,
        (ev) => {
          switch (ev.type) {
            case "transcript":
              setTranscript(ev.data.text);
              break;
            case "text":
              setText((t) => t + ev.data.delta);
              break;
            case "box":
              setBoxes((b) => [...b, ev.data]);
              break;
            case "telemetry":
              setTelemetry(ev.data);
              break;
            case "error":
              setError(ev.data.message);
              break;
          }
        },
        ctrl.signal,
      );
      setHealth("online");
    } catch (e) {
      if (!ctrl.signal.aborted) {
        setError(e instanceof Error ? e.message : "Request failed");
        if (e instanceof TypeError) setHealth("offline");
      }
    } finally {
      if (abortRef.current === ctrl) {
        abortRef.current = null;
        setBusy(false);
      }
    }
  };

  const cancel = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setBusy(false);
  };

  const healthBadge = {
    checking: ["bg-slate-500", "Checking backend…"],
    online: ["bg-emerald-400", "Backend online"],
    "no-key": ["bg-amber-400", "Backend has no API key"],
    offline: ["bg-red-400", "Backend asleep/offline — first request may take ~1 min"],
  }[health];

  return (
    <main className="mx-auto flex w-full max-w-7xl flex-1 flex-col gap-6 px-4 py-6 sm:px-6">
      <header className="flex flex-wrap items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-sky-500/15 text-sky-400">
          <ScanSearch className="h-6 w-6" />
        </div>
        <div>
          <h1 className="text-xl font-bold text-white">Field Inspection Assistant</h1>
          <p className="text-sm text-slate-400">Image + voice in · streaming analysis and live bounding boxes out</p>
        </div>
        <span className="ml-auto flex items-center gap-2 rounded-full border border-slate-800 px-3 py-1 text-xs text-slate-300">
          <span className={`h-2 w-2 rounded-full ${healthBadge[0]}`} /> {healthBadge[1]}
        </span>
      </header>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-400">Grounding canvas</h2>
            <button
              type="button"
              onClick={() => setShowBoxes((s) => !s)}
              data-testid="toggle-boxes"
              aria-pressed={showBoxes}
              className="flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
            >
              {showBoxes ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
              Boxes {showBoxes ? "on" : "off"}
            </button>
          </div>
          <GroundingCanvas
            src={imageUrl}
            boxes={boxes}
            showBoxes={showBoxes}
            hoveredId={hoveredId}
            onHover={setHoveredId}
          />
          <MediaUploader
            imageFile={imageFile}
            onImage={(f) => {
              setImageFile(f);
              resetResults();
            }}
            audio={audio}
            onAudio={setAudio}
            query={query}
            onQuery={setQuery}
            onSubmit={analyze}
            onCancel={cancel}
            busy={busy}
          />
        </div>
        <StreamingConsole
          text={text}
          transcript={transcript}
          boxes={boxes}
          telemetry={telemetry}
          streaming={busy}
          error={error}
          hoveredId={hoveredId}
          onHover={setHoveredId}
        />
      </div>
    </main>
  );
}
