"use client";

import { useEffect, useRef, useState } from "react";
import { ImageIcon } from "lucide-react";
import { projectBox, renderedImageRect, type Size } from "@/lib/projection";
import type { BoxEvent, Severity } from "@/lib/sse_client";

export const SEVERITY_COLOR: Record<Severity, string> = {
  HIGH: "#ef4444",
  MED: "#f59e0b",
  LOW: "#10b981",
};

type Props = {
  src: string | null;
  boxes: BoxEvent[];
  showBoxes: boolean;
  hoveredId: number | null;
  onHover: (id: number | null) => void;
};

export default function GroundingCanvas({ src, boxes, showBoxes, hoveredId, onHover }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [container, setContainer] = useState<Size>({ width: 0, height: 0 });
  const [natural, setNatural] = useState<Size>({ width: 0, height: 0 });

  // Re-measure on every size change (window resize, sidebar, zoom) so boxes never drift.
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setContainer({ width, height });
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const image = renderedImageRect(natural, container);
  const hovered = boxes.find((b) => b.id === hoveredId) ?? null;

  return (
    <div
      ref={containerRef}
      data-testid="grounding-canvas"
      className="relative h-[min(62vh,640px)] w-full overflow-hidden rounded-2xl border border-slate-800 bg-slate-950/80"
    >
      {src ? (
        // eslint-disable-next-line @next/next/no-img-element -- a local blob: URL, not an optimizable asset
        <img
          src={src}
          alt="Uploaded image"
          data-testid="grounding-image"
          className="absolute inset-0 h-full w-full select-none object-contain"
          onLoad={(e) => setNatural({ width: e.currentTarget.naturalWidth, height: e.currentTarget.naturalHeight })}
          draggable={false}
        />
      ) : (
        <div className="flex h-full flex-col items-center justify-center gap-3 text-slate-500">
          <ImageIcon className="h-10 w-10" />
          <p className="text-sm">Your image and its detected regions appear here</p>
        </div>
      )}

      {src && showBoxes && image.width > 0 && (
        <svg className="pointer-events-none absolute inset-0 h-full w-full" data-testid="box-layer">
          {boxes.map((box) => {
            const [top, left, bottom, right] = projectBox(box.box_2d, natural, container);
            const color = SEVERITY_COLOR[box.severity];
            const active = hoveredId === box.id;
            const dimmed = hoveredId !== null && !active;
            return (
              <g
                key={box.id}
                data-testid="grounding-box"
                data-label={box.label}
                className="box-enter pointer-events-auto cursor-pointer"
                style={{ opacity: dimmed ? 0.35 : 1 }}
                onMouseEnter={() => onHover(box.id)}
                onMouseLeave={() => onHover(null)}
              >
                <rect
                  x={left}
                  y={top}
                  width={right - left}
                  height={bottom - top}
                  rx={6}
                  fill={color}
                  fillOpacity={active ? 0.22 : 0.08}
                  stroke={color}
                  strokeWidth={active ? 3.5 : 2.5}
                />
                <foreignObject x={left} y={Math.max(top - 26, 0)} width={Math.max(right - left, 140)} height={24}>
                  <div
                    className="inline-flex max-w-full items-center gap-1 truncate rounded-md px-2 py-0.5 text-xs font-semibold text-white shadow"
                    style={{ backgroundColor: color }}
                  >
                    {box.id + 1}. {box.label}
                  </div>
                </foreignObject>
              </g>
            );
          })}
        </svg>
      )}

      {hovered && showBoxes && (
        <div
          data-testid="box-inspector"
          className="pointer-events-none absolute bottom-3 left-3 rounded-xl border border-slate-700 bg-slate-900/95 px-4 py-3 text-sm text-slate-200 shadow-xl"
        >
          <div className="flex items-center gap-2 font-semibold">
            <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: SEVERITY_COLOR[hovered.severity] }} />
            {hovered.label}
            <span
              className="rounded px-1.5 py-0.5 text-[10px] font-bold text-white"
              style={{ backgroundColor: SEVERITY_COLOR[hovered.severity] }}
            >
              {hovered.severity}
            </span>
          </div>
          <div className="mt-1 font-mono text-xs text-slate-400">
            box_2d [ymin, xmin, ymax, xmax] = [{hovered.box_2d.join(", ")}]
          </div>
        </div>
      )}
    </div>
  );
}
