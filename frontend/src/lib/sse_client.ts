/**
 * POST multipart data and read a Server-Sent Events response with fetch + ReadableStream.
 * (The browser's EventSource only supports GET, so it can't upload an image.)
 *
 * Network chunks do not respect event boundaries: one read() may hold half an event or three
 * events. SSEParser keeps a buffer and only emits an event once its blank-line terminator arrives.
 */

export type Severity = "LOW" | "MED" | "HIGH";
export type BoxEvent = { id: number; label: string; box_2d: [number, number, number, number]; severity: Severity };
export type Telemetry = {
  transcription_ms: number | null;
  ttft_ms: number | null;
  total_ms: number;
  image_width: number;
  image_height: number;
  model: string;
  boxes: number;
};
export type StreamEvent =
  | { type: "transcript"; data: { text: string; ms: number } }
  | { type: "text"; data: { delta: string } }
  | { type: "box"; data: BoxEvent }
  | { type: "telemetry"; data: Telemetry }
  | { type: "error"; data: { message: string } }
  | { type: "done"; data: Record<string, never> };

type RawEvent = { event: string; data: string };

export class SSEParser {
  private buffer = "";

  /** Feed decoded text; returns every event that is now complete. */
  feed(chunk: string): RawEvent[] {
    this.buffer += chunk.replace(/\r\n?/g, "\n");
    const events: RawEvent[] = [];
    let end: number;
    while ((end = this.buffer.indexOf("\n\n")) !== -1) {
      const block = this.buffer.slice(0, end);
      this.buffer = this.buffer.slice(end + 2);
      const parsed = parseBlock(block);
      if (parsed) events.push(parsed);
    }
    return events;
  }
}

function parseBlock(block: string): RawEvent | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (!line || line.startsWith(":")) continue; // ": ping" keep-alive comments
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  return data.length ? { event, data: data.join("\n") } : null;
}

const KNOWN = new Set(["transcript", "text", "box", "telemetry", "error", "done"]);

export async function streamAnalysis(
  url: string,
  form: FormData,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(url, { method: "POST", body: form, signal, headers: { Accept: "text/event-stream" } });
  if (!response.ok || !response.body) {
    let detail = `Server returned ${response.status}`;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder(); // stream: true keeps multi-byte characters split across chunks intact
  const parser = new SSEParser();
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      for (const raw of parser.feed(decoder.decode(value, { stream: true }))) {
        if (!KNOWN.has(raw.event)) continue;
        try {
          onEvent({ type: raw.event, data: JSON.parse(raw.data) } as StreamEvent);
        } catch {
          /* ignore a malformed event instead of killing the whole stream */
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}
