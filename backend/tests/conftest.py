"""Shared fixtures. No API key needed: the engine's two I/O seams (transcribe, token_stream) are
replaced by a scripted fake, while everything else (media processing, tag parsing, SSE encoding,
the FastAPI endpoint) is the real code."""

from __future__ import annotations

import io

import httpx
import pytest
from PIL import Image

from src.main import app
from src.multimodal_engine import MultimodalEngine

SCRIPT = (
    "## Findings\n"
    "- The upper-left support beam has a long crack.\n"
    '<box label="Cracked Support Beam" ymin="120" xmin="45" ymax="380" xmax="410" severity="HIGH" />\n'
    "- Water marks run down next to the conduit.\n"
    "<box label='Water Leakage' ymin='600' xmin='500' ymax='800' xmax='700' severity='medium'/>\n"
    "**Overall severity:** HIGH"
)
EXPECTED_TEXT = (
    "## Findings\n- The upper-left support beam has a long crack.\n\n"
    "- Water marks run down next to the conduit.\n\n**Overall severity:** HIGH"
)
WEBM_MAGIC = b"\x1a\x45\xdf\xa3" + b"\x9f\x42\x86\x81\x01" + b"\x00" * 64   # EBML header start


def chunked(text: str, size: int) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)]


class FakeEngine(MultimodalEngine):
    """Scripted model: streams SCRIPT in small chunks that split tags mid-attribute."""

    def __init__(self, script: str = SCRIPT, chunk_size: int = 7, transcript: str = "Highlight the cracked beam"):
        super().__init__(client=None, model="fake-vlm")
        self.script, self.chunk_size, self.transcript = script, chunk_size, transcript
        self.audio_seen = None
        self.query_seen = None
        self.stream_closed = False

    async def transcribe(self, audio):
        self.audio_seen = audio
        return self.transcript

    async def token_stream(self, image, query):
        self.query_seen = query
        try:
            for piece in chunked(self.script, self.chunk_size):
                yield piece
        finally:
            self.stream_closed = True


def make_image(width: int, height: int, fmt: str = "JPEG", mode: str = "RGB", orientation: int | None = None,
               color=(40, 90, 160)) -> bytes:
    img = Image.new(mode, (width, height), color if mode != "RGBA" else (*color, 0))
    buf = io.BytesIO()
    kwargs = {}
    if orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = orientation
        kwargs["exif"] = exif.tobytes()
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


@pytest.fixture
def fake_engine():
    engine = FakeEngine()
    app.state.engine = engine
    yield engine
    app.state.engine = None


@pytest.fixture
async def client(fake_engine):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


def parse_sse(body: str) -> list[tuple[str, str]]:
    """Minimal spec-following SSE parser -> [(event, data)]."""
    events, event, data = [], "message", []
    for line in body.replace("\r\n", "\n").split("\n"):
        if line == "":
            if data:
                events.append((event, "\n".join(data)))
            event, data = "message", []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    return events
