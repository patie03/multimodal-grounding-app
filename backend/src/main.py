"""FastAPI app: CORS, health check and the multimodal SSE endpoint."""

from __future__ import annotations

import os
from contextlib import aclosing

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import run_in_threadpool

from src.media_processor import (MAX_AUDIO_BYTES, MAX_IMAGE_BYTES, MediaError, prepare_audio,
                                 process_image)
from src.multimodal_engine import MAX_QUERY_CHARS, MultimodalEngine

load_dotenv()

app = FastAPI(title="Multimodal Grounding API", version="1.0.0")
app.state.engine = None          # tests inject a fake engine here

_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_origin_regex=os.getenv("ALLOWED_ORIGIN_REGEX") or None,   # e.g. https://.*\.vercel\.app
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


def get_engine() -> MultimodalEngine | None:
    if app.state.engine is None and (os.getenv("OPENAI_API_KEY") or "").strip():
        app.state.engine = MultimodalEngine.from_env()
    return app.state.engine


@app.exception_handler(MediaError)
async def _media_error(_: Request, exc: MediaError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)


@app.get("/health")
async def health() -> dict:
    engine = get_engine()
    return {"status": "ok", "model": engine.model if engine else None, "llm_configured": engine is not None}


async def _read_limited(upload: UploadFile, limit: int, what: str) -> bytes:
    if upload.size is not None and upload.size > limit:
        raise MediaError(f"{what} is too large.", status_code=413)
    data = await upload.read(limit + 1)          # never read more than limit+1 bytes
    if len(data) > limit:
        raise MediaError(f"{what} is too large.", status_code=413)
    return data


@app.post("/api/analyze")
async def analyze(
    request: Request,
    image: UploadFile = File(...),
    audio: UploadFile | None = File(None),
    query: str | None = Form(None),
):
    engine = get_engine()
    if engine is None:
        return JSONResponse({"detail": "OPENAI_API_KEY is not configured on the server."}, status_code=503)
    if query and len(query) > MAX_QUERY_CHARS:
        raise MediaError(f"Query is longer than {MAX_QUERY_CHARS} characters.")

    # Validate everything BEFORE the stream starts, so bad input is a normal 4xx response.
    raw_image = await _read_limited(image, MAX_IMAGE_BYTES, "Image")
    processed = await run_in_threadpool(process_image, raw_image)   # Pillow is CPU-bound: off the loop
    del raw_image                                                    # drop the full-size bytes early
    prepared_audio = None
    if audio is not None and audio.filename is not None:
        raw_audio = await _read_limited(audio, MAX_AUDIO_BYTES, "Audio")
        if raw_audio:
            prepared_audio = prepare_audio(raw_audio, audio.content_type)

    async def events():
        # aclosing(): a plain `break` would leave the generator (and the OpenAI HTTP stream) open
        # until garbage collection; aclosing closes it right away on disconnect or error.
        async with aclosing(engine.run(processed, query, prepared_audio)) as stream:
            async for event in stream:
                if await request.is_disconnected():
                    break
                yield event.to_sse()

    return EventSourceResponse(
        events(),
        ping=15,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("src.main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
