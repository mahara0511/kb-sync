"""Backend API with a fake answerer: contract, persistence, history, errors, Swagger schema."""

import json

import pytest
from fastapi.testclient import TestClient

from kbsync.api.app import create_app
from kbsync.api.db import ChatRepository
from kbsync.assistant import Answer, Citation

URL = "https://support.optisigns.com/hc/en-us/articles/1-YouTube"


class FakeAnswerer:
    def __init__(self, fail=False):
        self.calls: list[tuple[str, list]] = []
        self.fail = fail

    def __call__(self, question, history):
        self.calls.append((question, history))
        if self.fail:
            raise RuntimeError("quota exceeded")
        return Answer(text=f"- Step\n\nArticle URL: {URL}", citations=[Citation("YouTube", URL)])


@pytest.fixture
def answerer():
    return FakeAnswerer()


@pytest.fixture
def client(tmp_path, answerer):
    run_file = tmp_path / "last_run.json"
    run_file.write_text(json.dumps({"counts": {"added": 0, "skipped": 399}}), encoding="utf-8")
    app = create_app(
        answerer=answerer,
        store_stats=lambda: ("fileSearchStores/x", 399),
        repo=ChatRepository(str(tmp_path / "chat.db")),
        last_run_path=str(run_file),
        rate_limit_per_min=5,
    )
    return TestClient(app)


def test_chat_returns_answer_with_citations(client):
    r = client.post("/api/v1/chat", json={"message": "How do I add a YouTube video?"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"].endswith(f"Article URL: {URL}")
    assert body["citations"] == [{"title": "YouTube", "url": URL}]
    assert body["conversation_id"] and body["message_id"] and body["latency_ms"] >= 0


def test_conversation_history_is_sent_on_follow_up(client, answerer):
    first = client.post("/api/v1/chat", json={"message": "Add YouTube?"}).json()
    client.post("/api/v1/chat", json={"message": "And mute it?", "conversation_id": first["conversation_id"]})
    history = answerer.calls[1][1]
    assert history == [("user", "Add YouTube?"), ("model", first["answer"])]


def test_unknown_conversation_is_404_with_error_envelope(client):
    r = client.post("/api/v1/chat", json={"message": "hi", "conversation_id": "nope"})
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "not_found", "message": "Unknown conversation_id"}}


def test_validation_error_is_400(client):
    r = client.post("/api/v1/chat", json={"message": ""})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"


def test_model_failure_is_502(tmp_path):
    app = create_app(
        answerer=FakeAnswerer(fail=True),
        store_stats=lambda: ("s", 1),
        repo=ChatRepository(str(tmp_path / "c.db")),
        last_run_path=str(tmp_path / "none.json"),
    )
    r = TestClient(app).post("/api/v1/chat", json={"message": "hi"})
    assert r.status_code == 502 and r.json()["error"]["code"] == "upstream_error"


def test_rate_limit_is_429(client):
    codes = [client.post("/api/v1/chat", json={"message": "q"}).status_code for _ in range(6)]
    assert codes[:5] == [200] * 5 and codes[5] == 429


def test_feedback_on_answer_and_unknown_message(client):
    msg = client.post("/api/v1/chat", json={"message": "q"}).json()["message_id"]
    assert client.post(f"/api/v1/messages/{msg}/feedback", json={"rating": 1}).status_code == 204
    assert (
        client.post(f"/api/v1/messages/{msg}/feedback", json={"rating": -1, "comment": "x"}).status_code
        == 204
    )
    assert client.post("/api/v1/messages/nope/feedback", json={"rating": 1}).status_code == 404
    assert client.post(f"/api/v1/messages/{msg}/feedback", json={"rating": 5}).status_code == 400


def test_healthz_and_degraded(client, tmp_path):
    assert client.get("/healthz").json() == {
        "status": "ok",
        "store": "fileSearchStores/x",
        "documents": 399,
        "detail": None,
    }

    def broken():
        raise RuntimeError("store unreachable")

    app = create_app(answerer=FakeAnswerer(), store_stats=broken, repo=ChatRepository(str(tmp_path / "d.db")))
    assert TestClient(app).get("/healthz").json()["status"] == "degraded"


def test_latest_run(client, tmp_path):
    assert client.get("/api/v1/runs/latest").json()["counts"]["skipped"] == 399
    app = create_app(
        answerer=FakeAnswerer(),
        store_stats=lambda: ("s", 1),
        repo=ChatRepository(str(tmp_path / "e.db")),
        last_run_path=str(tmp_path / "missing.json"),
    )
    assert TestClient(app).get("/api/v1/runs/latest").status_code == 404


def test_swagger_and_openapi_are_served(client):
    assert client.get("/docs").status_code == 200
    spec = client.get("/openapi.json").json()
    assert {
        "/healthz",
        "/api/v1/chat",
        "/api/v1/messages/{message_id}/feedback",
        "/api/v1/runs/latest",
    } <= set(spec["paths"])
    assert "ErrorResponse" in spec["components"]["schemas"]
