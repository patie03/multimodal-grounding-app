"""Tests 3-4: SSE protocol over the real endpoint, coordinate normalization, chunk-split parsing."""

from __future__ import annotations

import json
from contextlib import aclosing

import pytest

from src.media_processor import process_image
from src.multimodal_engine import MAX_TAG_CHARS, BoxTagParser, normalize_box
from src.schemas import GroundedBox
from tests.conftest import EXPECTED_TEXT, SCRIPT, WEBM_MAGIC, FakeEngine, chunked, make_image, parse_sse


def files(with_audio: bool = False):
    f = {"image": ("site.jpg", make_image(1600, 1200), "image/jpeg")}
    if with_audio:
        f["audio"] = ("blob", WEBM_MAGIC, "audio/webm;codecs=opus")
    return f


# --- Test 3: SSE event formatting ------------------------------------------------------------

async def test_endpoint_streams_text_and_box_events_as_sse(client):
    resp = await client.post("/api/analyze", files=files(), data={"query": "Find damage"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "event: text" in resp.text and "event: box" in resp.text
    assert "data: " in resp.text

    events = parse_sse(resp.text)
    kinds = [e for e, _ in events]
    assert kinds[-2:] == ["telemetry", "done"]
    boxes = [GroundedBox.model_validate({k: v for k, v in json.loads(d).items() if k != "id"})
             for e, d in events if e == "box"]
    assert [b.label for b in boxes] == ["Cracked Support Beam", "Water Leakage"]
    assert boxes[0].box_2d == (120, 45, 380, 410) and boxes[0].severity == "HIGH"
    assert boxes[1].severity == "MED"                             # "medium" normalized

    text = "".join(json.loads(d)["delta"] for e, d in events if e == "text")
    assert text == EXPECTED_TEXT                                  # newlines survive, tags removed
    telemetry = json.loads(events[-2][1])
    assert telemetry["boxes"] == 2 and telemetry["ttft_ms"] is not None
    assert (telemetry["image_width"], telemetry["image_height"]) == (1600, 1200)


async def test_voice_query_is_transcribed_first_and_fused_with_typed_text(client, fake_engine):
    resp = await client.post("/api/analyze", files=files(with_audio=True), data={"query": "Be brief"})
    events = parse_sse(resp.text)
    assert events[0][0] == "transcript"
    assert json.loads(events[0][1])["text"] == "Highlight the cracked beam"
    assert fake_engine.audio_seen.filename == "audio.webm"        # browser "blob" renamed
    assert fake_engine.query_seen == "Be brief\nHighlight the cracked beam"
    assert json.loads(events[-2][1])["transcription_ms"] is not None


async def test_bad_upload_is_a_normal_4xx_not_a_broken_stream(client):
    resp = await client.post("/api/analyze", files={"image": ("x.jpg", b"not an image", "image/jpeg")})
    assert resp.status_code == 400
    assert resp.headers["content-type"].startswith("application/json")


async def test_missing_api_key_returns_503(client, monkeypatch):
    from src.main import app
    app.state.engine = None
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    resp = await client.post("/api/analyze", files=files())
    assert resp.status_code == 503


async def test_model_errors_are_reported_as_an_error_event(client, fake_engine):
    async def broken(image, query):
        raise RuntimeError("boom sk-secret")
        yield  # pragma: no cover
    fake_engine.token_stream = broken
    events = parse_sse((await client.post("/api/analyze", files=files())).text)
    errors = [json.loads(d)["message"] for e, d in events if e == "error"]
    assert errors == ["Analysis failed (RuntimeError)."]          # no secret, no traceback
    assert events[-1][0] == "done"


# --- Test 4: coordinate normalization ---------------------------------------------------------

@pytest.mark.parametrize("attrs, expected", [
    ({"ymin": "120", "xmin": "45", "ymax": "380", "xmax": "410"}, (120, 45, 380, 410)),
    ({"ymin": "-20", "xmin": "10", "ymax": "1200", "xmax": "990"}, (0, 10, 1000, 990)),    # clamped
    ({"ymin": "500", "xmin": "700", "ymax": "100", "xmax": "200"}, (100, 200, 500, 700)),  # swapped
    ({"ymin": "0.12", "xmin": "0.05", "ymax": "0.38", "xmax": "0.41"}, (120, 50, 380, 410)),  # 0-1 scale
    ({"ymin": "120.6", "xmin": "45.2", "ymax": "380", "xmax": "410"}, (121, 45, 380, 410)),  # rounded
])
def test_coordinates_are_normalized_into_0_1000(attrs, expected):
    box = normalize_box({"label": "x", **attrs})
    assert box.box_2d == expected
    ymin, xmin, ymax, xmax = box.box_2d
    assert 0 <= ymin < ymax <= 1000 and 0 <= xmin < xmax <= 1000


@pytest.mark.parametrize("attrs", [
    {"ymin": "100", "xmin": "100", "ymax": "100", "xmax": "300"},   # zero height
    {"ymin": "abc", "xmin": "1", "ymax": "2", "xmax": "3"},          # not a number
    {"ymin": "1", "xmin": "2", "ymax": "3"},                         # missing xmax
])
def test_unrepairable_boxes_are_dropped(attrs):
    assert normalize_box(attrs) is None


def test_schema_rejects_out_of_range_coordinates():
    with pytest.raises(ValueError):
        GroundedBox(label="x", box_2d=(0, 0, 1001, 10))


# --- Chunk-boundary robustness (the #1 streaming bug) -----------------------------------------

def run_parser(pieces):
    parser, text, boxes = BoxTagParser(), "", []
    for piece in pieces:
        for kind, value in parser.feed(piece):
            text, boxes = (text + value, boxes) if kind == "text" else (text, boxes + [value])
    for kind, value in parser.flush():
        text += value
    return text, boxes


def test_tags_split_at_every_possible_position_still_parse():
    for cut in range(1, len(SCRIPT)):
        text, boxes = run_parser([SCRIPT[:cut], SCRIPT[cut:]])
        assert [b.label for b in boxes] == ["Cracked Support Beam", "Water Leakage"], cut
        assert text == EXPECTED_TEXT, cut


@pytest.mark.parametrize("size", [1, 2, 3, 5, 13, 64])
def test_any_chunk_size_gives_the_same_result(size):
    text, boxes = run_parser(chunked(SCRIPT, size))
    assert text == EXPECTED_TEXT and len(boxes) == 2


def test_a_lone_less_than_sign_is_not_swallowed():
    text, boxes = run_parser(["cost < 5 and x <", "b> bold"])
    assert text == "cost < 5 and x <b> bold" and boxes == []


def test_unclosed_tag_does_not_grow_the_buffer_forever():
    parser = BoxTagParser()
    out = parser.feed('<box label="' + "a" * (MAX_TAG_CHARS * 3))
    assert len(parser.buffer) <= MAX_TAG_CHARS
    assert any(kind == "text" for kind, _ in out)


async def test_closing_the_stream_early_closes_the_model_stream():
    engine = FakeEngine(chunk_size=3)
    image = process_image(make_image(64, 64))
    async with aclosing(engine.run(image, "q")) as events:
        first = await anext(events)
        assert first.event == "text"
    assert engine.stream_closed is True
