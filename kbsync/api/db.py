"""SQLite persistence for conversations, messages, citations and feedback (ARCHITECTURE.md §5.3)."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation (
  id          TEXT PRIMARY KEY,
  created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS message (
  id              TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversation(id) ON DELETE CASCADE,
  role            TEXT NOT NULL CHECK (role IN ('user','model')),
  content         TEXT NOT NULL,
  latency_ms      INTEGER,
  created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  seq             INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_message_conv ON message(conversation_id, seq);
CREATE TABLE IF NOT EXISTS message_citation (
  message_id  TEXT NOT NULL REFERENCES message(id) ON DELETE CASCADE,
  position    INTEGER NOT NULL,
  title       TEXT NOT NULL,
  url         TEXT NOT NULL,
  PRIMARY KEY (message_id, position)
);
CREATE TABLE IF NOT EXISTS feedback (
  message_id  TEXT PRIMARY KEY REFERENCES message(id) ON DELETE CASCADE,
  rating      SMALLINT NOT NULL CHECK (rating IN (-1, 1)),
  comment     TEXT,
  created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


@dataclass(frozen=True)
class StoredMessage:
    id: str
    role: str
    content: str


class ChatRepository:
    def __init__(self, path: str = "chat.db"):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        self._lock = threading.Lock()

    def conversation_exists(self, conversation_id: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM conversation WHERE id = ?", (conversation_id,)).fetchone()
        return row is not None

    def create_conversation(self) -> str:
        cid = str(uuid.uuid4())
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO conversation (id) VALUES (?)", (cid,))
        return cid

    def history(self, conversation_id: str, limit: int = 10) -> list[StoredMessage]:
        rows = self._conn.execute(
            "SELECT id, role, content FROM message WHERE conversation_id = ? ORDER BY seq DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()
        return [StoredMessage(*r) for r in reversed(rows)]

    def add_turn(
        self,
        conversation_id: str,
        question: str,
        answer: str,
        citations: list[tuple[str, str]],
        latency_ms: int,
    ) -> str:
        """Store the user message and the model answer atomically; returns the answer's id."""
        answer_id = str(uuid.uuid4())
        with self._lock, self._conn:
            (seq,) = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM message WHERE conversation_id = ?", (conversation_id,)
            ).fetchone()
            self._conn.execute(
                "INSERT INTO message (id, conversation_id, role, content, seq) VALUES (?, ?, 'user', ?, ?)",
                (str(uuid.uuid4()), conversation_id, question, seq + 1),
            )
            self._conn.execute(
                "INSERT INTO message (id, conversation_id, role, content, latency_ms, seq)"
                " VALUES (?, ?, 'model', ?, ?, ?)",
                (answer_id, conversation_id, answer, latency_ms, seq + 2),
            )
            self._conn.executemany(
                "INSERT INTO message_citation (message_id, position, title, url) VALUES (?, ?, ?, ?)",
                [(answer_id, i, title, url) for i, (title, url) in enumerate(citations, start=1)],
            )
        return answer_id

    def is_answer(self, message_id: str) -> bool:
        row = self._conn.execute("SELECT role FROM message WHERE id = ?", (message_id,)).fetchone()
        return bool(row and row[0] == "model")

    def save_feedback(self, message_id: str, rating: int, comment: str | None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO feedback (message_id, rating, comment) VALUES (?, ?, ?)"
                " ON CONFLICT(message_id) DO UPDATE SET rating = excluded.rating, comment = excluded.comment",
                (message_id, rating, comment),
            )

    def feedback(self, message_id: str) -> tuple[int, str | None] | None:
        return self._conn.execute(
            "SELECT rating, comment FROM feedback WHERE message_id = ?", (message_id,)
        ).fetchone()
