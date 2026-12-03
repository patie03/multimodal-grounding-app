"use client";

import { useEffect, useRef } from "react";
import ReactMarkdown from "react-markdown";
import { AudioLines, Gauge, ListChecks, Sparkles } from "lucide-react";
import { SEVERITY_COLOR } from "@/components/GroundingCanvas";
import type { BoxEvent, Telemetry } from "@/lib/sse_client";

type Props = {
  text: string;
  transcript: string | null;
  boxes: BoxEvent[];
  telemetry: Telemetry | null;
  streaming: boolean;
  error: string | null;
  hoveredId: number | null;
  onHover: (id: number | null) => void;
};

export default function StreamingConsole(props: Props) {
  const { text, transcript, boxes, telemetry, streaming, error, hoveredId, onHover } = props;
  const scrollRef = useRef<HTMLDivElement>(null);

  // Auto-scroll only while the user is already near the bottom (don't fight manual scrolling).
  useEffect(() => {
    const el = scrollRef.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 120) el.scrollTop = el.scrollHeight;
  }, [text]);

  return (
    <div className="flex flex-col gap-4">
      {transcript !== null && (
        <section data-testid="transcript" className="rounded-2xl border border-violet-500/30 bg-violet-500/10 p-4">
          <h3 className="mb-1 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-violet-300">
            <AudioLines className="h-4 w-4" /> Your voice query (Whisper)
          </h3>
          <p className="text-sm text-slate-100">{transcript || "(no speech detected)"}</p>
        </section>
      )}

      <section className="rounded-2xl border border-slate-800 bg-slate-900/60">
        <h3 className="flex items-center gap-2 border-b border-slate-800 px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-slate-400">
          <Sparkles className="h-4 w-4 text-sky-400" /> Live analysis
          {streaming && <span className="ml-auto h-2 w-2 animate-ping rounded-full bg-sky-400" />}
        </h3>
        <div ref={scrollRef} data-testid="analysis-text" className="prose-console h-64 overflow-y-auto px-4 py-3 text-sm">
          {text ? (
            <ReactMarkdown>{text + (streaming ? " ▍" : "")}</ReactMarkdown>
          ) : (
            <p className="text-slate-500">{streaming ? "Waiting for the first token…" : "Results stream in here."}</p>
          )}
          {error && <p className="mt-2 rounded-lg bg-red-500/10 px-3 py-2 text-red-300">⚠ {error}</p>}
        </div>
      </section>

      {boxes.length > 0 && (
        <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
          <h3 className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
            <ListChecks className="h-4 w-4" /> Detected regions ({boxes.length})
          </h3>
          <ul className="space-y-1">
            {boxes.map((b) => (
              <li
                key={b.id}
                onMouseEnter={() => onHover(b.id)}
                onMouseLeave={() => onHover(null)}
                className={`flex cursor-default items-center gap-2 rounded-lg px-2 py-1 text-sm ${hoveredId === b.id ? "bg-slate-800" : ""}`}
              >
                <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: SEVERITY_COLOR[b.severity] }} />
                <span className="flex-1 truncate text-slate-200">
                  {b.id + 1}. {b.label}
                </span>
                <span className="font-mono text-[11px] text-slate-500">[{b.box_2d.join(", ")}]</span>
                <span
                  className="rounded px-1.5 text-[10px] font-bold text-white"
                  style={{ backgroundColor: SEVERITY_COLOR[b.severity] }}
                >
                  {b.severity}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <LatencyBar telemetry={telemetry} />
    </div>
  );
}

function LatencyBar({ telemetry }: { telemetry: Telemetry | null }) {
  const asr = telemetry?.transcription_ms ?? null;
  const ttft = telemetry?.ttft_ms ?? null;
  const total = telemetry?.total_ms ?? null;
  const stream = total !== null ? Math.max(total - (asr ?? 0) - (ttft ?? 0), 0) : null;
  const pct = (v: number | null) => (total && v ? `${(v / total) * 100}%` : "0%");
  const fmt = (v: number | null) => (v === null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`);

  return (
    <section data-testid="latency" className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
      <h3 className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
        <Gauge className="h-4 w-4" /> Latency {telemetry && <span className="ml-auto font-normal normal-case">{telemetry.model}</span>}
      </h3>
      <div className="mb-3 flex h-3 overflow-hidden rounded-full bg-slate-800">
        <div className="bg-violet-500 transition-all" style={{ width: pct(asr) }} />
        <div className="bg-amber-400 transition-all" style={{ width: pct(ttft) }} />
        <div className="bg-sky-500 transition-all" style={{ width: pct(stream) }} />
      </div>
      <dl className="grid grid-cols-3 gap-2 text-center text-xs">
        <div>
          <dt className="text-violet-300">Transcription</dt>
          <dd className="font-mono text-sm text-slate-100">{fmt(asr)}</dd>
        </div>
        <div>
          <dt className="text-amber-300">Time to first token</dt>
          <dd className="font-mono text-sm text-slate-100">{fmt(ttft)}</dd>
        </div>
        <div>
          <dt className="text-sky-300">Total</dt>
          <dd className="font-mono text-sm text-slate-100">{fmt(total)}</dd>
        </div>
      </dl>
    </section>
  );
}
