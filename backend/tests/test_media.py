"""Tests 1-2: image downsampling + EXIF orientation, and browser audio (WebM) preparation."""

from __future__ import annotations

import base64
import io

import httpx
import pytest
from openai import AsyncOpenAI
from PIL import Image

from src.media_processor import MediaError, prepare_audio, process_image
from tests.conftest import WEBM_MAGIC, make_image


def decode(data_url: str) -> Image.Image:
    assert data_url.startswith("data:image/jpeg;base64,")
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1])))


# --- Test 1: image downsampling & EXIF orientation ------------------------------------------

def test_large_image_is_downsampled_to_2048_keeping_aspect_ratio_and_rgb():
    result = process_image(make_image(4000, 3000))
    img = decode(result.data_url)
    assert (result.width, result.height) == (2048, 1536)          # 4:3 preserved
    assert img.size == (2048, 1536)
    assert img.mode == "RGB"
    assert (result.original_width, result.original_height) == (4000, 3000)


def test_exif_orientation_is_applied_before_resizing():
    # A phone photo stored as 4000x3000 landscape pixels, tagged "rotate 90 CW" (orientation 6).
    raw = Image.new("RGB", (4000, 3000), "white")
    raw.paste((255, 0, 0), (0, 0, 400, 300))                      # red marker in the stored top-left
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    raw.save(buf, format="JPEG", exif=exif.tobytes())

    result = process_image(buf.getvalue())
    img = decode(result.data_url)
    assert img.size == (1536, 2048)                               # portrait, as the user sees it
    assert (result.original_width, result.original_height) == (3000, 4000)
    r, g, b = img.getpixel((img.width - 20, 20))                  # marker is now top-RIGHT
    assert r > 200 and g < 80 and b < 80
    assert img.getexif().get(0x0112) in (None, 1)                 # tag removed: nobody rotates twice


def test_small_image_is_not_upscaled():
    result = process_image(make_image(800, 600, fmt="PNG"))
    assert (result.width, result.height) == (800, 600)


def test_transparent_png_becomes_rgb_on_white():
    result = process_image(make_image(300, 200, fmt="PNG", mode="RGBA"))
    img = decode(result.data_url)
    assert img.mode == "RGB"
    assert min(img.getpixel((150, 100))) > 240                    # white, not black


@pytest.mark.parametrize("raw, status", [
    (b"", 400),
    (b"definitely not an image", 400),
    (make_image(50, 50, fmt="GIF", mode="P"), 400),               # format not allowed
])
def test_bad_images_are_rejected(raw, status):
    with pytest.raises(MediaError) as err:
        process_image(raw)
    assert err.value.status_code == status


def test_decompression_bomb_is_rejected():
    img = Image.new("1", (9000, 9000))                            # 81 MP, tiny file
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    with pytest.raises(MediaError) as err:
        process_image(buf.getvalue())
    assert err.value.status_code == 413


# --- Test 2: WebM audio format validation ---------------------------------------------------

def test_browser_webm_recording_gets_a_webm_filename():
    audio = prepare_audio(WEBM_MAGIC, "audio/webm;codecs=opus")
    assert audio.filename == "audio.webm"
    assert audio.mime == "audio/webm"
    assert audio.as_upload() == ("audio.webm", WEBM_MAGIC, "audio/webm")


def test_blob_with_wrong_or_missing_type_is_identified_by_its_bytes():
    assert prepare_audio(WEBM_MAGIC, "application/octet-stream").filename == "audio.webm"
    assert prepare_audio(WEBM_MAGIC, None).filename == "audio.webm"
    safari = b"\x00\x00\x00\x1cftypM4A " + b"\x00" * 32
    assert prepare_audio(safari, "audio/mp4").filename == "audio.m4a"
    wav = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32
    assert prepare_audio(wav, "audio/wav").filename == "audio.wav"


def test_unknown_or_empty_audio_is_rejected():
    with pytest.raises(MediaError):
        prepare_audio(b"", "audio/webm")
    with pytest.raises(MediaError):
        prepare_audio(b"hello world", "text/plain")


async def test_openai_sdk_sends_the_webm_payload_with_the_right_filename():
    """End-to-end on the HTTP layer: what the SDK would actually send to the Whisper endpoint."""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.read()
        return httpx.Response(200, json={"text": "highlight the cracked beam"})

    client = AsyncOpenAI(api_key="test-key", base_url="https://api.test/v1",
                         http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    audio = prepare_audio(WEBM_MAGIC, "audio/webm;codecs=opus")
    result = await client.audio.transcriptions.create(model="whisper-1", file=audio.as_upload())

    assert result.text == "highlight the cracked beam"
    assert seen["url"].endswith("/audio/transcriptions")
    assert b'filename="audio.webm"' in seen["body"]
    assert b"Content-Type: audio/webm" in seen["body"]
    assert WEBM_MAGIC in seen["body"]


def test_api_key_pasted_with_trailing_newline_is_cleaned(monkeypatch):
    """Regression: a key copied with `pbcopy` kept its newline on Render -> 'connection error'."""
    from src.multimodal_engine import MultimodalEngine
    monkeypatch.setenv("OPENAI_API_KEY", '  "sk-test-123"\n')
    engine = MultimodalEngine.from_env()
    assert engine.client.api_key == "sk-test-123"
