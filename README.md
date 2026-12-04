# 🔎 Multimodal Grounding App: Field Inspection Assistant

An inspector uploads a photo, **asks a question out loud**, and watches the answer **stream in** while labeled bounding boxes **snap onto the image** in real time.

- **Frontend:** Next.js 16 (App Router, React 19, TypeScript, Tailwind CSS 4, Lucide icons)
- **Backend:** FastAPI (Python 3.11, uv), Pillow, OpenAI Whisper (speech-to-text), GPT-4o (vision + grounding), `sse-starlette`
- **Live app:** https://multimodal-grounding-app.vercel.app
- **Backend API:** https://multimodal-grounding-app.onrender.com (health check: `/health`)
- **Video walkthrough (5:45):** https://youtu.be/FFcDH0Oi_Kg

## System architecture

```mermaid
sequenceDiagram
    autonumber
    actor U as Inspector
    participant C as Next.js client<br/>(MediaUploader)
    participant API as FastAPI /api/analyze
    participant MP as media_processor<br/>(Pillow, audio sniffing)
    participant ASR as Whisper API
    participant VLM as GPT-4o<br/>(grounding engine)
    participant G as GroundingCanvas<br/>+ StreamingConsole

    U->>C: drop image + record voice (MediaRecorder, WebM/Opus)
    C->>API: POST multipart/form-data (image, audio, query)
    API->>MP: validate, EXIF-rotate, RGB, downsample to ≤2048 px, base64
    API->>MP: sniff audio bytes → name it audio.webm
    API-->>C: 200 text/event-stream opens
    API->>ASR: transcribe(audio.webm)
    ASR-->>API: "Highlight the cracked beam…"
    API-->>C: event: transcript
    API->>VLM: stream chat completion (image + fused query)
    loop every token
        VLM-->>API: delta ("<bo", "x label=…", …)
        API->>API: BoxTagParser buffers until a tag closes
        API-->>C: event: text {delta}
        API-->>C: event: box {label, box_2d, severity} (when a tag completes)
    end
    API-->>C: event: telemetry {transcription_ms, ttft_ms, total_ms}
    API-->>C: event: done
    C->>G: append markdown, project box_2d → pixels, animate box in
```

## Project structure

```
multimodal-grounding-app/
├── README.md · ai_prompt_log.md · docker-compose.yml · .gitignore
├── backend/
│   ├── pyproject.toml · uv.lock · .env.example · Dockerfile
│   ├── src/
│   │   ├── main.py              # FastAPI app, CORS, upload limits, SSE endpoint
│   │   ├── schemas.py           # GroundedBox, Telemetry, StreamEvent (Pydantic)
│   │   ├── media_processor.py   # Pillow pipeline + browser-audio preparation
│   │   └── multimodal_engine.py # prompt, incremental <box/> parser, async event generator
│   └── tests/                   # test_media.py, test_streaming.py (+ conftest with a fake model)
└── frontend/
    ├── package.json · .env.example · Dockerfile · playwright.config.ts
    ├── src/
    │   ├── app/page.tsx         # dashboard: state, run/cancel, health badge
    │   ├── components/
    │   │   ├── MediaUploader.tsx    # drag-and-drop, mic recorder with waveform + timer, text box
    │   │   ├── GroundingCanvas.tsx  # image + SVG overlay, hover inspector, toggle
    │   │   └── StreamingConsole.tsx # transcript, live markdown, region list, latency bar
    │   └── lib/
    │       ├── sse_client.ts    # fetch + ReadableStream SSE parser (POST with a body)
    │       └── projection.ts    # [0,1000] → rendered pixel math (object-fit: contain)
    └── tests/
        ├── projection.spec.ts   # Test 5 (pure math, no browser)
        └── e2e_smoke.spec.ts    # Playwright: upload → stream → aligned boxes → resize
```

## Installation & setup

### Backend (uv)
```bash
cd backend
uv sync
cp .env.example .env          # then put your OPENAI_API_KEY in .env
uv run uvicorn src.main:app --reload --port 8000
# check: http://localhost:8000/health
```

### Frontend (npm)
Needs Node.js 20.9 or newer.
```bash
cd frontend
npm install
cp .env.example .env.local    # NEXT_PUBLIC_API_URL=http://localhost:8000
npm run dev                   # http://localhost:3000
```

## Environment variables

| Where | Variable | Example | Purpose |
|---|---|---|---|
| backend | `OPENAI_API_KEY` | `sk-...` | Whisper + GPT-4o calls (**secret**, never committed) |
| backend | `PORT` | `8000` | Port uvicorn listens on (Render sets it automatically) |
| backend | `ALLOWED_ORIGINS` | `http://localhost:3000,https://my-app.vercel.app` | CORS allow-list (comma-separated) |
| backend | `ALLOWED_ORIGIN_REGEX` | `https://my-app-.*\.vercel\.app` | Optional: allow Vercel preview URLs |
| backend | `VLM_MODEL` | `gpt-4o` | Vision model used for grounding |
| backend | `TRANSCRIBE_MODEL` | `whisper-1` | Speech-to-text model |
| backend | `MAX_IMAGE_EDGE` | `2048` | Longest edge sent to the model |
| frontend | `NEXT_PUBLIC_API_URL` | `https://my-api.onrender.com` | Backend base URL (public, built into the page) |

## Visual grounding specification

**1. The model's output format.** The system prompt asks GPT-4o for markdown plus one self-closing tag per region:
```
<box label="Cracked Support Beam" ymin="120" xmin="45" ymax="380" xmax="410" severity="HIGH" />
```
Coordinates are integers on a **0–1000 scale relative to the whole image**, so they don't depend on the image's pixel size.

**2. Buffering on the server (`BoxTagParser`).** Tokens arrive in arbitrary pieces (`<bo` | `x label="Cra` | …). The parser keeps one accumulating buffer:
- text that can't be part of a tag is released immediately (so the console streams smoothly);
- a trailing `<`, `<b`, `<bo` is held back in case the next token completes `<box`;
- once a tag's closing `>` arrives it is parsed (attribute order and quote style don't matter) and removed from the text;
- an unclosed tag longer than 600 characters is released as text, so the buffer can't grow forever.

**3. Normalization (`normalize_box`).** Numbers are rounded; values on a 0–1 scale are multiplied by 1000; everything is clamped to `[0, 1000]`; swapped min/max are fixed; zero-area or non-numeric boxes are dropped. `GroundedBox` (Pydantic) then guarantees `0 ≤ ymin < ymax ≤ 1000` and `0 ≤ xmin < xmax ≤ 1000` before anything is sent.

**4. Re-projection in the browser (`projection.ts`).** The image is shown with `object-fit: contain`, so it is scaled by `s = min(containerW / naturalW, containerH / naturalH)` and centered, leaving empty bands:

```
drawnW = naturalW·s   drawnH = naturalH·s
offsetX = (containerW − drawnW)/2   offsetY = (containerH − drawnH)/2
top  = offsetY + ymin/1000 · drawnH     left  = offsetX + xmin/1000 · drawnW
bottom = offsetY + ymax/1000 · drawnH   right = offsetX + xmax/1000 · drawnW
```

A `ResizeObserver` re-measures the container on every size change, and the SVG overlay re-renders, so boxes stay on the same pixels when the window is resized. The backend also applies the photo's **EXIF orientation** before sending it, so the model sees the image the same way the browser shows it.

**5. Wire protocol (SSE over `text/event-stream`).** Every `data:` field is JSON, so a newline inside a token can't break the framing.

| Event | Data | When |
|---|---|---|
| `transcript` | `{"text": "...", "ms": 812.4}` | after Whisper, if audio was sent |
| `text` | `{"delta": "..."}` | every piece of explanation text |
| `box` | `{"id": 0, "label": "...", "box_2d": [ymin, xmin, ymax, xmax], "severity": "HIGH"}` | as soon as a tag completes |
| `error` | `{"message": "..."}` | model/provider failure (no secrets, no stack trace) |
| `telemetry` | `{"transcription_ms", "ttft_ms", "total_ms", "image_width", "image_height", "model", "boxes"}` | end of the run |
| `done` | `{}` | always last |

Bad input (not an image, too large, unknown audio) is rejected **before** the stream opens, as a normal JSON `400`/`413`.

## Execution commands

```bash
# backend
cd backend && uv run uvicorn src.main:app --reload --port 8000
cd backend && uv run pytest -v                 # Tests 1–4 (+ extras), no API key needed

# frontend
cd frontend && npm run dev
cd frontend && npm test                        # Test 5 (projection math), no browser needed
cd frontend && npx playwright install chromium && npm run test:e2e   # optional browser smoke test

# everything in containers (Option B)
docker compose up --build                      # http://localhost:3000
```

## Test suite

| Assignment test | Where | What it checks |
|---|---|---|
| 1. Image downsampling & EXIF | `backend/tests/test_media.py` | 4000×3000 → 2048×1536, RGB; an orientation-6 photo becomes portrait 1536×2048 and the marker pixel moves to the right corner; PNG transparency → white; bad files and decompression bombs rejected |
| 2. WebM audio validation | `backend/tests/test_media.py` | `audio/webm;codecs=opus` → `audio.webm`; a nameless "blob" is identified by its bytes; the **real OpenAI SDK** (on a mock HTTP transport) sends `filename="audio.webm"` + `Content-Type: audio/webm` |
| 3. SSE event formatting | `backend/tests/test_streaming.py` | `httpx.AsyncClient` → `content-type: text/event-stream`, `event: text` + `event: box` lines, valid box JSON, text identical to the input minus tags, `telemetry` + `done` last |
| 4. Coordinate normalization | `backend/tests/test_streaming.py` | clamping, swapping, 0–1 scale, rounding; every box obeys `0 ≤ y ≤ 1000`, `0 ≤ x ≤ 1000` |
| 5. Responsive projection | `frontend/tests/projection.spec.ts` | `[100,200,500,600]` on 1000×1000 in 500×500 → `[50,100,250,300]`; letterbox and pillarbox offsets; same relative position at any container size |
| Extras | both | tag split at **every** character position, every chunk size, lone `<` not swallowed, unclosed tag bounded, stream closed early → model stream closed, model error → `error` event without secrets, 400 on bad upload, 503 without a key, voice + text fused; Playwright e2e: boxes within 1 px of the image pixels before and after a resize, hover inspector, toggle |

The backend tests replace only the two network calls (Whisper and GPT-4o) with a scripted fake; Pillow, the parser, the SSE encoding and the FastAPI endpoint are the real code.

## Deployment

- **Backend → Render** (Web Service, root directory `backend`, runtime Docker). Secrets: `OPENAI_API_KEY`; `ALLOWED_ORIGINS=https://<your-app>.vercel.app`. The free tier sleeps after inactivity, so the first request can take about a minute (the UI shows a "Backend asleep" badge).
- **Frontend → Vercel** (root directory `frontend`). Environment variable: `NEXT_PUBLIC_API_URL=https://<your-api>.onrender.com`.
- **Option B:** `docker compose up --build` runs both containers (backend :8000, frontend :3000).

## AI audit log summary

Full details, reproductions and diffs are in [`ai_prompt_log.md`](ai_prompt_log.md).

1. **Chunk-split tags:** the draft ran the `<box/>` regex on each raw chunk. With realistic 7–40 character chunks it found **0 of 2** boxes and showed raw tag text to the user. Fixed with an accumulating buffer parser, tested at every split position.
2. **Canvas coordinate drift:** the draft positioned boxes with percentages of the container. With `object-fit: contain` on a wide photo, the box was **74 px too high and 54 % too tall** at 1440×900. Fixed with the letterbox-aware projection and a `ResizeObserver`.
3. **WebM rejected by Whisper:** the draft passed raw bytes, so the SDK uploaded them as `filename="upload"` with no extension. Fixed by sniffing the bytes and naming the file `audio.webm` (`.m4a` for Safari).
4. **EXIF orientation + memory:** the draft sent portrait phone photos to the model sideways (2048×1536 instead of 1536×2048) and accepted any image size. Fixed with `exif_transpose`, a 2048 px cap, a 15 MB upload limit and a pixel limit.
5. **Key with an invisible newline on Render:** the pasted key ended in `\n`, an illegal HTTP header value that the SDK reports as a connection error. The key is now trimmed (tested).
6. **Stream leak on disconnect:** after a client disconnects, the draft left the model stream open. Fixed with `aclosing()` at every generator level (tested).

## Known limitations
- GPT-4o's boxes are approximate; models trained for grounding (e.g. Gemini) are tighter. The parser and canvas don't depend on the model.
- Render's free tier sleeps; the first request after a pause is slow.
- Uploads are processed in memory (15 MB image / 25 MB audio caps keep that bounded).
