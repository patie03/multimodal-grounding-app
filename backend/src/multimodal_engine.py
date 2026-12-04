"""VLM prompt formatting, incremental <box/> tag parsing and the async event generator.

The model streams ordinary markdown and, inline, self-closing tags such as
    <box label="Cracked beam" ymin="120" xmin="45" ymax="380" xmax="410" severity="HIGH" />
Tokens arrive in arbitrary pieces ("<bo", "x label=\"cr", ...), so BoxTagParser keeps an
accumulating buffer: plain text is released as soon as it can't be part of a tag, and a tag is only
parsed once its closing ">" has arrived.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from pydantic import ValidationError

from src.media_processor import PreparedAudio, ProcessedImage
from src.schemas import COORD_MAX, COORD_MIN, GroundedBox, StreamEvent, Telemetry

DEFAULT_MODEL = os.getenv("VLM_MODEL", "gpt-4o")
TRANSCRIBE_MODEL = os.getenv("TRANSCRIBE_MODEL", "whisper-1")
MAX_TAG_CHARS = 600          # an unclosed "<box" longer than this is treated as plain text
MAX_BOXES = 25
MAX_QUERY_CHARS = 2000
DEFAULT_QUERY = "Identify the most important objects, defects or UI elements in this image and rate their severity."

SYSTEM_PROMPT = """You are a visual inspection assistant with precise visual grounding.
Answer the user's request about the image in short markdown (a heading, then bullet points).
For EVERY region you mention, also emit exactly one self-closing tag on its own line:
<box label="short name" ymin="Y1" xmin="X1" ymax="Y2" xmax="X2" severity="LOW|MED|HIGH" />
Coordinate rules:
- Integers on a 0-1000 scale relative to the full image: (0,0) is the top-left corner,
  (1000,1000) is the bottom-right corner. y is vertical, x is horizontal.
- ymin < ymax and xmin < xmax. The box must TIGHTLY enclose only that region: estimate each edge
  precisely (e.g. 137, 612), do not round to multiples of 100 and do not split the image into a grid.
- label: a short descriptive name of what is inside (e.g. "Front flower center"), not "object1".
- Use double quotes, no other attributes, never put the tag inside a code block.
At most {max_boxes} boxes. If nothing matches the request, say so and emit no tags."""

_TAG_START = re.compile(r"</?box\b", re.IGNORECASE)
_ATTR = re.compile(r"""(\w+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'/>]+))""")
_PARTIAL_PREFIXES = ("<", "<b", "<bo", "</", "</b", "</bo")
_SEVERITY_ALIASES = {"LOW": "LOW", "MED": "MED", "MEDIUM": "MED", "MODERATE": "MED", "HIGH": "HIGH",
                     "CRITICAL": "HIGH", "SEVERE": "HIGH"}


def normalize_box(attrs: dict[str, str]) -> GroundedBox | None:
    """Turn raw tag attributes into a valid GroundedBox, or None if they can't be repaired."""
    try:
        raw = [float(attrs[k]) for k in ("ymin", "xmin", "ymax", "xmax")]
    except (KeyError, ValueError):
        return None
    if all(0.0 <= v <= 1.0 for v in raw) and any(v != int(v) for v in raw):
        raw = [v * 1000 for v in raw]              # model used a 0-1 scale
    ymin, xmin, ymax, xmax = (min(max(round(v), COORD_MIN), COORD_MAX) for v in raw)
    ymin, ymax = sorted((ymin, ymax))
    xmin, xmax = sorted((xmin, xmax))
    severity = _SEVERITY_ALIASES.get(attrs.get("severity", "MED").strip().upper(), "MED")
    label = attrs.get("label", "").strip() or "Region"
    try:
        return GroundedBox(label=label[:120], box_2d=(ymin, xmin, ymax, xmax), severity=severity)
    except ValidationError:
        return None                                 # e.g. zero-area box


@dataclass
class BoxTagParser:
    """Incremental parser: feed() token deltas, get back ("text", str) / ("box", GroundedBox)."""

    buffer: str = ""
    rejected_tags: int = 0
    _out: list = field(default_factory=list)

    def feed(self, chunk: str) -> list[tuple[str, object]]:
        self.buffer += chunk
        self._out = []
        while self.buffer:
            m = _TAG_START.search(self.buffer)
            if m is None:
                self._release_safe_text()
                break
            if m.start() > 0:
                self._emit_text(self.buffer[: m.start()])
                self.buffer = self.buffer[m.start():]
            end = self.buffer.find(">")
            if end == -1:
                if len(self.buffer) > MAX_TAG_CHARS:   # never closed: don't buffer forever
                    self._emit_text(self.buffer[:1])
                    self.buffer = self.buffer[1:]
                    continue
                break                                  # wait for more tokens
            tag, self.buffer = self.buffer[: end + 1], self.buffer[end + 1:]
            self._handle_tag(tag)
        return self._out

    def flush(self) -> list[tuple[str, object]]:
        """End of stream: whatever is left can only be text."""
        self._out = []
        if self.buffer:
            self._emit_text(self.buffer)
            self.buffer = ""
        return self._out

    def _release_safe_text(self) -> None:
        # Keep a trailing "<", "<b", "<bo" ... because the next token may complete "<box".
        for k in range(min(len(self.buffer), 4), 0, -1):
            if self.buffer[-k:].lower() in _PARTIAL_PREFIXES:
                self._emit_text(self.buffer[:-k])
                self.buffer = self.buffer[-k:]
                return
        self._emit_text(self.buffer)
        self.buffer = ""

    def _handle_tag(self, tag: str) -> None:
        if tag.startswith("</"):
            return                                     # stray "</box>": drop it
        attrs = {m.group(1).lower(): next(g for g in m.groups()[1:] if g is not None)
                 for m in _ATTR.finditer(tag)}
        box = normalize_box(attrs)
        if box is None:
            self.rejected_tags += 1
        else:
            self._out.append(("box", box))

    def _emit_text(self, text: str) -> None:
        if not text:
            return
        if self._out and self._out[-1][0] == "text":
            self._out[-1] = ("text", self._out[-1][1] + text)
        else:
            self._out.append(("text", text))


class MultimodalEngine:
    """Orchestrates: (audio -> transcript) + image + query -> streamed text and box events."""

    def __init__(self, client=None, model: str = DEFAULT_MODEL, transcribe_model: str = TRANSCRIBE_MODEL):
        self.client = client
        self.model = model
        self.transcribe_model = transcribe_model

    @classmethod
    def from_env(cls) -> "MultimodalEngine":
        from openai import AsyncOpenAI

        # Keys pasted into a hosting dashboard often carry an invisible trailing newline or spaces.
        # Inside an HTTP header that is invalid, and the SDK reports it as a *connection* error.
        api_key = (os.getenv("OPENAI_API_KEY") or "").strip().strip('"').strip("'")
        return cls(AsyncOpenAI(api_key=api_key, timeout=120, max_retries=1))

    # --- I/O seams (overridden by the tests' fake engine) -------------------------------
    async def transcribe(self, audio: PreparedAudio) -> str:
        result = await self.client.audio.transcriptions.create(
            model=self.transcribe_model, file=audio.as_upload())
        return (result.text or "").strip()

    async def token_stream(self, image: ProcessedImage, query: str) -> AsyncIterator[str]:
        stream = await self.client.chat.completions.create(
            model=self.model,
            stream=True,
            temperature=0.1,
            max_completion_tokens=1200,
            messages=build_messages(image, query),
        )
        async with stream:                             # closes the HTTP stream on cancel/disconnect
            async for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content

    # --- orchestration -----------------------------------------------------------------
    async def run(self, image: ProcessedImage, query: str | None = None,
                  audio: PreparedAudio | None = None) -> AsyncIterator[StreamEvent]:
        t0 = time.perf_counter()
        transcription_ms = ttft_ms = None
        boxes = 0
        try:
            parts = [query.strip()] if query and query.strip() else []
            if audio is not None:
                t_audio = time.perf_counter()
                transcript = await self.transcribe(audio)
                transcription_ms = round((time.perf_counter() - t_audio) * 1000, 1)
                yield StreamEvent(event="transcript", data={"text": transcript, "ms": transcription_ms})
                if transcript:
                    parts.append(transcript)
            full_query = ("\n".join(parts) or DEFAULT_QUERY)[:MAX_QUERY_CHARS]

            parser = BoxTagParser()
            t_model = time.perf_counter()
            tokens = self.token_stream(image, full_query)
            try:
                async for token in tokens:
                    if ttft_ms is None:
                        ttft_ms = round((time.perf_counter() - t_model) * 1000, 1)
                    for kind, value in parser.feed(token):
                        ev = self._to_event(kind, value, boxes)
                        if ev is not None:
                            boxes += ev.event == "box"
                            yield ev
            finally:
                await tokens.aclose()
            for kind, value in parser.flush():
                yield self._to_event(kind, value, boxes)
        except Exception as exc:                      # report, never leak the traceback or key
            yield StreamEvent(event="error", data={"message": _safe_error(exc)})
        yield StreamEvent(event="telemetry", data=Telemetry(
            transcription_ms=transcription_ms, ttft_ms=ttft_ms,
            total_ms=round((time.perf_counter() - t0) * 1000, 1),
            image_width=image.width, image_height=image.height,
            model=self.model, boxes=boxes).model_dump())
        yield StreamEvent(event="done", data={})

    @staticmethod
    def _to_event(kind: str, value, boxes_so_far: int) -> StreamEvent | None:
        if kind == "text":
            return StreamEvent(event="text", data={"delta": value})
        if boxes_so_far >= MAX_BOXES:
            return None
        return StreamEvent(event="box", data={"id": boxes_so_far, **value.model_dump()})


def build_messages(image: ProcessedImage, query: str) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT.format(max_boxes=MAX_BOXES)},
        {"role": "user", "content": [
            {"type": "text", "text": f"Image size: {image.width}x{image.height} pixels.\nRequest: {query}"},
            {"type": "image_url", "image_url": {"url": image.data_url, "detail": "high"}},
        ]},
    ]


def _safe_error(exc: Exception) -> str:
    name = type(exc).__name__
    if name == "AuthenticationError":
        return "The server's OpenAI API key was rejected."
    if name == "RateLimitError":
        return "OpenAI rate limit or quota reached. Try again in a moment."
    if name in ("APITimeoutError", "APIConnectionError"):
        return "Could not reach the model provider. Try again."
    if name == "BadRequestError":
        return "The model provider rejected the request (check the audio/image format)."
    return f"Analysis failed ({name})."
