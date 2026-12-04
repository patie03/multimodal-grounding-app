# AI Prompt Log & Code Audit

**Student:** Patience Kalanga
**AI assistant used:** Claude (Anthropic), in a chat-based coding session
**Date:** December 2026

## 1. Prompt used

Adapted from the course's sample prompt:

```text
You are a Principal Full-Stack AI Systems Architect specializing in multimodal vision-language interfaces.
Build a production-grade multimodal system in Python 3.11 (FastAPI) and Next.js (React 19 / App Router)
featuring visual grounding and real-time Server-Sent Events (SSE) streaming.

Backend (FastAPI):
- Ingest multipart/form-data with an image (PNG/JPEG) and an optional audio file (WAV/MP3/WEBM) or text query.
- If audio is provided, transcribe it with the OpenAI Whisper API (client.audio.transcriptions.create).
- src/media_processor.py: Pillow resize above 2048x2048 keeping aspect ratio, convert to RGB, base64-encode.
- src/multimodal_engine.py: call GPT-4o for visual grounding. For each key entity emit
  <box label='...' ymin='...' xmin='...' ymax='...' xmax='...' severity='LOW|MED|HIGH' /> on a 0-1000 scale.
- Stream with sse-starlette: `event: text` for token deltas, `event: box` whenever a <box ... /> tag is completed.

Frontend (Next.js / React):
- MediaUploader: image drag-and-drop + browser audio recording with MediaRecorder.
- GroundingCanvas: responsive image with an HTML5 canvas or SVG overlay; draw labeled, color-coded boxes as
  `box` events arrive, mapping [0,1000] to naturalWidth vs. rendered clientWidth.
- StreamingConsole: real-time text with auto-scroll.

My additions:
- Tests must run without an API key: fake ONLY the two network calls, run the real Pillow/parser/SSE code.
- A latency bar (transcription time, TTFT, total), a hover inspector and a boxes on/off toggle.
- Deploy: backend on Render (Docker), frontend on Vercel; also a docker-compose option.
```

## 2. How I audited

I took the first draft and tested each risk from the assignment with a small script (`draft_engine.py` + `repro.py`, the draft code is quoted below) before accepting anything. Every fix has a regression test.

| Risk from the assignment | Result in the draft | Status |
|---|---|---|
| Aspect ratio / coordinate mismatch | Boxes positioned as % of the container → 74 px off | ❌ fixed (Bug 2) |
| Buffer splitting in chunked SSE parsing | Regex per raw chunk → 0 of 2 boxes found | ❌ fixed (Bug 1) |
| Audio ingestion & WebM decoding | Raw bytes uploaded as `filename="upload"` | ❌ fixed (Bug 3) |
| Base64 memory overhead | Downsampled, but no size/pixel limits and no EXIF handling | ⚠️ fixed (Bug 4) |
| Zero blocking I/O on the event loop | Pillow ran inside the async endpoint | ⚠️ fixed (design note) |
| Streaming memory leaks | Model stream left open after the client disconnects | ❌ fixed (Bug 5) |

## 3. Bugs found (before → after)

### Bug 1: Box tags split across chunks were never parsed
The draft looked for complete tags inside each streamed chunk:

**Before**
```python
for chunk in token_iter:                       # chunk = one model delta, e.g. "x label='Cra"
    found = False
    for m in TAG.finditer(chunk):
        found = True
        yield {"event": "box", "data": m.groups()}
    if not found:
        yield {"event": "text", "data": chunk}  # half-tags go to the user as text
```

**Reproduction** (same model output, different chunk sizes):
```text
draft, whole string at once  -> boxes: 2
draft, 7-char chunks  -> boxes: 0, raw tag text shown to user: True
draft, 16-char chunks -> boxes: 0, raw tag text shown to user: True
draft, 40-char chunks -> boxes: 0, raw tag text shown to user: True
fixed, 7/16/40-char chunks -> boxes: 2
```
It only works when the whole answer arrives in one piece, which never happens with real streaming. The user would also see half-tags like `<box label='Cra` in the console.

**After** (`BoxTagParser` in `multimodal_engine.py`)
```python
def feed(self, chunk):
    self.buffer += chunk
    while self.buffer:
        m = _TAG_START.search(self.buffer)
        if m is None:
            self._release_safe_text()        # keep a trailing "<", "<b", "<bo" for the next token
            break
        self._emit_text(self.buffer[:m.start()])
        self.buffer = self.buffer[m.start():]
        end = self.buffer.find(">")
        if end == -1:
            if len(self.buffer) > MAX_TAG_CHARS:   # never closed: don't buffer forever
                ...
            break                                  # wait for more tokens
        tag, self.buffer = self.buffer[:end + 1], self.buffer[end + 1:]
        self._handle_tag(tag)                      # any attribute order, ' or " quotes
```
Tests: `test_tags_split_at_every_possible_position_still_parse` (cuts the stream at **every** character), `test_any_chunk_size_gives_the_same_result`, `test_a_lone_less_than_sign_is_not_swallowed`, `test_unclosed_tag_does_not_grow_the_buffer_forever`.

### Bug 2: Boxes drifted off the image (container % instead of image pixels)
The draft overlay used CSS percentages of the canvas container:

**Before**
```tsx
<div style={{ position: "absolute",
              top: `${ymin / 10}%`, left: `${xmin / 10}%`,
              height: `${(ymax - ymin) / 10}%`, width: `${(xmax - xmin) / 10}%` }} />
```
The image uses `object-fit: contain`, so a wide photo in the canvas area gets empty bands above and below.

**Measured** in the running app at 1440×900 (container 723×556 px, photo 1600×800 → drawn 723×361 px with a 97 px band on top), for the box `[120, 45, 380, 410]`:

| | top | height |
|---|---|---|
| Draft (% of container) | 66.7 px | 144.6 px |
| Correct (on the image) | 140.7 px | 94.0 px |
| Error | **74 px too high** | **54 % too tall** |

Resizing the window made it worse, because nothing re-measured.

**After** (`lib/projection.ts` + `GroundingCanvas.tsx`)
```ts
const scale = Math.min(container.width / natural.width, container.height / natural.height);
const width = natural.width * scale, height = natural.height * scale;
const left0 = (container.width - width) / 2, top0 = (container.height - height) / 2;
return [top0 + ymin/1000 * height, left0 + xmin/1000 * width, top0 + ymax/1000 * height, left0 + xmax/1000 * width];
```
plus a `ResizeObserver` on the container so every resize recomputes the boxes. Tests: Test 5 `[100,200,500,600] → [50,100,250,300]`, letterbox/pillarbox cases, and the Playwright e2e test, which checks the drawn rectangle is within **1 px** of the image pixels before and after resizing from 1400 px to 760 px wide.

### Bug 3: Browser audio would be rejected by Whisper (no file extension)
**Before**
```python
audio_bytes = await audio.read()
await client.audio.transcriptions.create(model="whisper-1", file=audio_bytes)
```
I captured what the SDK actually sends for this call (mock HTTP transport):
```text
name="file"; filename="upload"   Content-Type: application/octet-stream
```
Chrome's `MediaRecorder` produces `audio/webm;codecs=opus` (Safari produces `audio/mp4`), and a recorded Blob often arrives named just `blob`. The transcription API picks the decoder from the file extension, so a file called `upload` with no extension is rejected as an unsupported format.

**After** (`media_processor.prepare_audio`)
```python
for test, ext, mime in _AUDIO_SIGNATURES:        # EBML header -> webm, OggS -> ogg, RIFF/WAVE -> wav, ftyp -> m4a
    if test(raw):
        return PreparedAudio(filename=f"audio.{ext}", content=raw, mime=mime)
...
await client.audio.transcriptions.create(model=..., file=audio.as_upload())   # ("audio.webm", bytes, "audio/webm")
```
The bytes decide the format (not the browser's label), and size is capped at the API's 25 MB limit. Tests: `test_browser_webm_recording_gets_a_webm_filename`, `test_blob_with_wrong_or_missing_type_is_identified_by_its_bytes`, and `test_openai_sdk_sends_the_webm_payload_with_the_right_filename`, which runs the real OpenAI SDK against a mock transport and checks for `filename="audio.webm"` and `Content-Type: audio/webm`.

### Bug 4: Phone photos sent sideways + unbounded image memory
**Before**
```python
img = Image.open(io.BytesIO(raw)).convert("RGB")
img.thumbnail((2048, 2048))
```
Phone cameras store landscape pixels plus an EXIF "rotate" tag. Browsers apply the tag, but Pillow doesn't by default. **Reproduction:** a photo the browser shows as portrait 3000×4000 was sent to the model as **2048×1536 landscape**, so every box would be rotated relative to what the user sees. There was also no limit on file size or pixel count (a tiny PNG can decode to 80+ megapixels).

**After**
```python
if probe.width * probe.height > Image.MAX_IMAGE_PIXELS: raise ...   # 60 MP cap, checked before decoding
img.draft("RGB", (max_edge, max_edge))   # JPEG: decode at reduced size
img = ImageOps.exif_transpose(img)       # rotate pixels the way the browser shows them
img = _to_rgb(img)                       # transparent PNG -> white background, not black
img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
```
plus a 15 MB upload limit read with `upload.read(limit + 1)`, and `del raw_image` right after processing. Pillow runs in `run_in_threadpool`, so a big image doesn't block other requests' streams. Tests: `test_exif_orientation_is_applied_before_resizing` (marker pixel ends up top-right), `test_large_image_is_downsampled_to_2048_keeping_aspect_ratio_and_rgb`, `test_transparent_png_becomes_rgb_on_white`, `test_decompression_bomb_is_rejected`.

### Bug 5: The model stream stayed open after the user left (streaming leak)
**Before**
```python
async def events():
    async for event in engine.run(...):
        if await request.is_disconnected():
            break
        yield event
```
`break` leaves an async generator suspended. It is only closed whenever garbage collection gets to it, so the OpenAI HTTP stream keeps generating (and billing) tokens. **Reproduction:**
```text
draft: model stream closed right after disconnect? False
fixed (aclosing): model stream closed right after disconnect? True
```
**After**
```python
async with aclosing(engine.run(processed, query, prepared_audio)) as stream:   # main.py
    ...
tokens = self.token_stream(image, full_query)                                 # multimodal_engine.py
try:
    async for token in tokens: ...
finally:
    await tokens.aclose()
...
async with stream:          # the OpenAI AsyncStream itself
```
Every generator level closes the one below it. In the browser, the `AbortController` cancels the fetch, blob URLs are revoked, and microphone tracks plus the `AudioContext` are released. Test: `test_closing_the_stream_early_closes_the_model_stream`.

### Bug 6 (found after deploying): the key worked locally but "could not reach the model provider" on Render
Locally everything worked. On Render the very first call failed in under a second with the UI message *"Could not reach the model provider."* The key was correct. I had copied it with a shell command (`grep … | pbcopy`), which also copied the line's **trailing newline**, and pasted that into Render's environment variable box. `python-dotenv` strips it locally; Render keeps it. The SDK puts the key in the `Authorization` header, and a header value ending in `\n` is illegal HTTP:

```text
h11.LocalProtocolError: Illegal header value b'Bearer sk-abc\n'
```
The OpenAI SDK reports that as `APIConnectionError`, so it looked like a network problem.

**Before**
```python
return cls(AsyncOpenAI(timeout=120, max_retries=1))      # reads OPENAI_API_KEY as-is
```
**After**
```python
api_key = (os.getenv("OPENAI_API_KEY") or "").strip().strip('"').strip("'")
return cls(AsyncOpenAI(api_key=api_key, timeout=120, max_retries=1))
```
Test: `test_api_key_pasted_with_trailing_newline_is_cleaned`.

### Smaller fixes
- **SSE framing:** `data:` is always JSON (`{"delta": "..."}`), so tokens containing newlines can't break events. The client parser buffers until the blank line, handles `\r\n` and ignores `: ping` comments.
- **Bad input is a normal 4xx:** validation happens before the stream opens, so the browser gets a clear `400`/`413` instead of a half-open stream.
- **Errors don't leak secrets:** provider errors become `event: error` with a fixed message (tested with an exception containing `sk-secret`).
- **Coordinates are normalized:** clamped to `[0, 1000]`, swapped min/max fixed, 0–1 scale detected, zero-area boxes dropped (Test 4).

## 4. Known limitations
- GPT-4o's box placement is approximate. The pipeline is model-independent, so a grounding-specialized model (e.g. Gemini) can be swapped in with `VLM_MODEL` + a different client.
- Render's free tier sleeps; the first request after a pause is slow.
- Uploads are processed in memory (capped at 15 MB image / 25 MB audio).

## 5. My verification (tick after doing it myself)
- [ ] `uv run pytest -v` passes on my Mac
- [ ] `npm test` (Test 5) passes on my Mac
- [x] A real voice query shows its transcript in the UI (WebM accepted by Whisper)
- [ ] Boxes stay on the image when I resize the browser window
