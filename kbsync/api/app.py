"""OptiBot Backend API (FastAPI).

    uvicorn kbsync.api.app:app --reload        # then open http://127.0.0.1:8000/docs (Swagger UI)

Env: GEMINI_API_KEY (or API_KEY), STORE_ID, GEMINI_MODEL, CHAT_DB_PATH (chat.db),
LAST_RUN_PATH (last_run.json), CORS_ORIGINS (comma-separated), RATE_LIMIT_PER_MIN (20).
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response

from kbsync.api.db import ChatRepository
from kbsync.api.schemas import ChatRequest, ChatResponse, Citation, ErrorResponse, Feedback, Health
from kbsync.assistant import DEFAULT_MODEL, Answer, ask

Answerer = Callable[[str, list[tuple[str, str]]], Answer]  # (question, history) -> Answer
StoreStats = Callable[[], tuple[str | None, int | None]]  # () -> (store id, active documents)

DESCRIPTION = """
OptiBot answers OptiSigns support questions **only from the synced help-center articles**
(Gemini File Search) and cites up to 3 `Article URL:` lines per reply.

* `POST /api/v1/chat`: ask a question; pass `conversation_id` to keep context.
* `POST /api/v1/messages/{message_id}/feedback`: rate an answer.
* `GET /api/v1/runs/latest`: summary of the last daily sync (added / updated / skipped).

Errors use one envelope: `{"error": {"code": "...", "message": "..."}}`.
"""

ERRORS = {
    400: {"model": ErrorResponse, "description": "Invalid request"},
    404: {"model": ErrorResponse, "description": "Not found"},
    429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    502: {"model": ErrorResponse, "description": "Upstream model/store error"},
}


class RateLimiter:
    """Sliding one-minute window per client IP (in memory, single instance)."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > 60:
                hits.popleft()
            if len(hits) >= self.per_minute:
                return False
            hits.append(now)
            return True


def _gemini_dependencies() -> tuple[Answerer, StoreStats]:
    """Real Gemini-backed answerer and store stats, built lazily from the environment."""
    from google import genai

    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or os.getenv("API_KEY")
    store = os.getenv("STORE_ID")
    model = os.getenv("GEMINI_MODEL") or DEFAULT_MODEL
    if not key or not store:
        raise RuntimeError("GEMINI_API_KEY and STORE_ID must be set")
    client = genai.Client(api_key=key)

    def answerer(question: str, history: list[tuple[str, str]]) -> Answer:
        return ask(client, store, question, model, history)

    def stats() -> tuple[str | None, int | None]:
        return store, int(client.file_search_stores.get(name=store).active_documents_count or 0)

    return answerer, stats


def create_app(
    answerer: Answerer | None = None,
    store_stats: StoreStats | None = None,
    repo: ChatRepository | None = None,
    last_run_path: str | None = None,
    rate_limit_per_min: int | None = None,
) -> FastAPI:
    load_dotenv()
    app = FastAPI(
        title="OptiBot Backend API",
        version="1.0.0",
        description=DESCRIPTION,
        openapi_tags=[
            {"name": "chat", "description": "Ask OptiBot and rate its answers"},
            {"name": "ops", "description": "Health and sync status"},
        ],
    )
    origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["*"]
        )

    state = {"answerer": answerer, "stats": store_stats}
    chat_repo = repo or ChatRepository(os.getenv("CHAT_DB_PATH", "chat.db"))
    run_file = Path(last_run_path or os.getenv("LAST_RUN_PATH", "last_run.json"))
    limiter = RateLimiter(rate_limit_per_min or int(os.getenv("RATE_LIMIT_PER_MIN", "20")))

    def deps() -> tuple[Answerer, StoreStats]:
        if state["answerer"] is None or state["stats"] is None:
            state["answerer"], state["stats"] = _gemini_dependencies()
        return state["answerer"], state["stats"]

    def error(status_code: int, code: str, message: str) -> JSONResponse:
        return JSONResponse(status_code=status_code, content={"error": {"code": code, "message": message}})

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        code = {400: "bad_request", 404: "not_found", 429: "rate_limited", 502: "upstream_error"}
        return error(exc.status_code, code.get(exc.status_code, "error"), str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", []) if p != "body")
        return error(400, "bad_request", f"{where}: {first.get('msg', 'invalid request')}")

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/docs")

    @app.get("/healthz", response_model=Health, tags=["ops"], summary="Liveness + store check")
    def healthz():
        try:
            store, documents = deps()[1]()
            return Health(status="ok", store=store, documents=documents)
        except Exception as exc:
            return Health(
                status="degraded", store=os.getenv("STORE_ID"), documents=None, detail=str(exc)[:200]
            )

    @app.post(
        "/api/v1/chat",
        response_model=ChatResponse,
        responses=ERRORS,
        tags=["chat"],
        summary="Ask OptiBot a question",
    )
    def chat(body: ChatRequest, request: Request):
        if not limiter.allow(request.client.host if request.client else "unknown"):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests; try again in a minute")
        if body.conversation_id and not chat_repo.conversation_exists(body.conversation_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation_id")
        conversation_id = body.conversation_id or chat_repo.create_conversation()
        history = [(m.role, m.content) for m in chat_repo.history(conversation_id)]
        started = time.monotonic()
        try:
            answer = deps()[0](body.message, history)
        except Exception as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Model call failed: {exc}") from exc
        latency_ms = int((time.monotonic() - started) * 1000)
        message_id = chat_repo.add_turn(
            conversation_id,
            body.message,
            answer.text,
            [(c.title, c.url) for c in answer.citations],
            latency_ms,
        )
        return ChatResponse(
            conversation_id=conversation_id,
            message_id=message_id,
            answer=answer.text,
            citations=[Citation(title=c.title, url=c.url) for c in answer.citations],
            latency_ms=latency_ms,
        )

    @app.post(
        "/api/v1/messages/{message_id}/feedback",
        status_code=status.HTTP_204_NO_CONTENT,
        responses={404: ERRORS[404], 400: ERRORS[400]},
        tags=["chat"],
        summary="Thumbs up/down on an answer",
    )
    def feedback(message_id: str, body: Feedback):
        if not chat_repo.is_answer(message_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown answer message_id")
        chat_repo.save_feedback(message_id, body.rating, body.comment)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get(
        "/api/v1/runs/latest",
        tags=["ops"],
        responses={404: ERRORS[404]},
        summary="Summary of the last sync run (written by main.py)",
    )
    def latest_run() -> dict:
        if not run_file.exists():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No sync run recorded yet")
        return json.loads(run_file.read_text(encoding="utf-8"))

    return app


app = create_app()
