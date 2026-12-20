"""Request/response models. They drive validation and the Swagger UI (docs/API_SPEC.md §F)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

EXAMPLE_URL = "https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000, description="The user's question.")
    conversation_id: str | None = Field(
        default=None,
        description="Continue an earlier conversation (its history is sent to the model). Omit to start one.",
    )

    model_config = ConfigDict(json_schema_extra={"examples": [{"message": "How do I add a YouTube video?"}]})


class Citation(BaseModel):
    title: str
    url: str


class ChatResponse(BaseModel):
    conversation_id: str
    message_id: str = Field(description="Id of the answer; use it to send feedback.")
    answer: str = Field(description="Markdown, at most 5 bullets, ending with `Article URL:` lines.")
    citations: list[Citation] = Field(max_length=3)
    latency_ms: int

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "conversation_id": "5b0e4c1e-1f7a-4a8e-9a43-2f1f3c1e0a11",
                    "message_id": "0c7d8f43-5a43-4c8b-a1f6-2d6f6f0c2b55",
                    "answer": "- Go to **Files/Assets** → **Apps** → **YouTube**\n- Paste the video URL\n"
                    f"- Click **Save**\n\nArticle URL: {EXAMPLE_URL}",
                    "citations": [{"title": "How to Use YouTube with OptiSigns", "url": EXAMPLE_URL}],
                    "latency_ms": 2140,
                }
            ]
        }
    )


class Feedback(BaseModel):
    rating: Literal[-1, 1] = Field(description="1 = helpful, -1 = not helpful.")
    comment: str | None = Field(default=None, max_length=1000)


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    store: str | None
    documents: int | None
    detail: str | None = None


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody
