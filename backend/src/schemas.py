"""Typed payloads shared by the media processor, the engine and the SSE endpoint."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

COORD_MIN = 0
COORD_MAX = 1000
Severity = Literal["LOW", "MED", "HIGH"]


class GroundedBox(BaseModel):
    """One detected region. box_2d = [ymin, xmin, ymax, xmax] on a 0-1000 scale."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    box_2d: tuple[int, int, int, int]
    severity: Severity = "MED"

    @field_validator("label")
    @classmethod
    def _clean_label(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("label must not be blank")
        return v

    @model_validator(mode="after")
    def _check_box(self) -> "GroundedBox":
        ymin, xmin, ymax, xmax = self.box_2d
        for c in self.box_2d:
            if not COORD_MIN <= c <= COORD_MAX:
                raise ValueError(f"coordinate {c} is outside [{COORD_MIN}, {COORD_MAX}]")
        if ymin >= ymax or xmin >= xmax:
            raise ValueError("box must have ymin < ymax and xmin < xmax")
        return self


class Telemetry(BaseModel):
    transcription_ms: float | None = None
    ttft_ms: float | None = None
    total_ms: float
    image_width: int
    image_height: int
    model: str
    boxes: int


EventType = Literal["transcript", "text", "box", "telemetry", "error", "done"]


class StreamEvent(BaseModel):
    """What goes over the wire: `event: <type>` + `data: <json>`."""

    event: EventType
    data: dict

    def to_sse(self) -> dict:
        # sse-starlette accepts dicts with these keys. `data` is JSON, so newlines inside a
        # token never break the SSE framing (a raw "\n" would start a new `data:` line).
        return {"event": self.event, "data": _json(self.data)}


def _json(d: dict) -> str:
    import json

    return json.dumps(d, ensure_ascii=False, separators=(",", ":"))
