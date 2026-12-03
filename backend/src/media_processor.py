"""Image and audio pre-processing.

Image: validate -> fix EXIF orientation -> RGB -> downsample (longest edge <= MAX_IMAGE_EDGE)
       -> JPEG -> base64 data URL for the VLM.
Audio: validate size -> detect the real container from its magic bytes -> give it a filename with
       the right extension, because the transcription API decides the format from the filename.
"""

from __future__ import annotations

import base64
import io
import os
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_EDGE = int(os.getenv("MAX_IMAGE_EDGE", "2048"))
MAX_IMAGE_BYTES = 15 * 1024 * 1024          # upload limit
MAX_AUDIO_BYTES = 25 * 1024 * 1024          # Whisper API file limit
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
JPEG_QUALITY = 88

# Refuse decompression bombs (e.g. a tiny PNG that expands to 50,000 x 50,000 pixels).
Image.MAX_IMAGE_PIXELS = 60_000_000


class MediaError(ValueError):
    """Bad user input (wrong type, too big, corrupt). The API turns it into HTTP 400/413."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ProcessedImage:
    data_url: str           # "data:image/jpeg;base64,..."
    width: int              # size AFTER orientation fix + downsampling
    height: int
    original_width: int
    original_height: int
    jpeg_bytes: int


@dataclass(frozen=True)
class PreparedAudio:
    filename: str           # e.g. "audio.webm" (extension is what the API looks at)
    content: bytes
    mime: str

    def as_upload(self) -> tuple[str, bytes, str]:
        """The (filename, bytes, content_type) tuple the OpenAI SDK accepts as `file=`."""
        return (self.filename, self.content, self.mime)


def process_image(raw: bytes, max_edge: int = MAX_IMAGE_EDGE) -> ProcessedImage:
    if not raw:
        raise MediaError("The image file is empty.")
    if len(raw) > MAX_IMAGE_BYTES:
        raise MediaError("Image is larger than 15 MB.", status_code=413)
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            fmt = probe.format
            if probe.width * probe.height > Image.MAX_IMAGE_PIXELS:
                raise Image.DecompressionBombError("too many pixels")
            probe.verify()                      # cheap integrity check, no full decode
    except Image.DecompressionBombError as exc:
        raise MediaError("Image has too many pixels.", status_code=413) from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise MediaError("File is not a readable image.") from exc
    if fmt not in ALLOWED_IMAGE_FORMATS:
        raise MediaError(f"Unsupported image format {fmt}; use PNG, JPEG or WEBP.")

    with Image.open(io.BytesIO(raw)) as img:    # verify() invalidates the first handle
        orientation = img.getexif().get(0x0112, 1)
        w0, h0 = img.size
        original_size = (h0, w0) if orientation in (5, 6, 7, 8) else (w0, h0)
        img.draft("RGB", (max_edge, max_edge))  # JPEG: decode at reduced size when possible
        img = ImageOps.exif_transpose(img)      # phone photos: rotate pixels, drop the tag
        if img.mode != "RGB":
            img = _to_rgb(img)
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)  # keeps aspect ratio
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
        width, height = img.size

    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return ProcessedImage(
        data_url=f"data:image/jpeg;base64,{encoded}",
        width=width,
        height=height,
        original_width=original_size[0],
        original_height=original_size[1],
        jpeg_bytes=buf.tell(),
    )


def _to_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))  # transparent -> white, not black
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img.convert("RGB")


# (magic-byte test, extension, mime)
_AUDIO_SIGNATURES: list[tuple[Callable[[bytes], bool], str, str]] = [
    (lambda b: b[:4] == b"\x1a\x45\xdf\xa3", "webm", "audio/webm"),   # EBML (WebM/Matroska)
    (lambda b: b[:4] == b"OggS", "ogg", "audio/ogg"),
    (lambda b: b[:4] == b"RIFF" and b[8:12] == b"WAVE", "wav", "audio/wav"),
    (lambda b: b[:3] == b"ID3" or (len(b) > 1 and b[0] == 0xFF and (b[1] & 0xE0) == 0xE0), "mp3", "audio/mpeg"),
    (lambda b: b[4:8] == b"ftyp", "m4a", "audio/mp4"),                 # Safari MediaRecorder
]
_MIME_EXT = {
    "audio/webm": "webm", "video/webm": "webm", "audio/ogg": "ogg", "audio/wav": "wav",
    "audio/x-wav": "wav", "audio/wave": "wav", "audio/mpeg": "mp3", "audio/mp3": "mp3",
    "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/aac": "m4a",
}


def prepare_audio(raw: bytes, content_type: str | None = None) -> PreparedAudio:
    """Turn a browser recording into an upload the transcription API accepts.

    MediaRecorder sends `audio/webm;codecs=opus` (Chrome/Firefox) or `audio/mp4` (Safari), and a
    Blob from FormData may arrive named just "blob". Without a matching extension the API rejects
    the file, so we sniff the bytes and name it ourselves.
    """
    if not raw:
        raise MediaError("The audio recording is empty.")
    if len(raw) > MAX_AUDIO_BYTES:
        raise MediaError("Audio is larger than 25 MB.", status_code=413)
    for test, ext, mime in _AUDIO_SIGNATURES:
        if test(raw):
            return PreparedAudio(filename=f"audio.{ext}", content=raw, mime=mime)
    base_mime = (content_type or "").split(";")[0].strip().lower()
    if base_mime in _MIME_EXT:
        ext = _MIME_EXT[base_mime]
        return PreparedAudio(filename=f"audio.{ext}", content=raw, mime=base_mime)
    raise MediaError("Unsupported audio format; record WebM, OGG, WAV, MP3 or M4A.")
