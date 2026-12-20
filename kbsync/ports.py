"""Interfaces to the outside world. The pipeline depends only on these, so tests use fakes."""

from __future__ import annotations

from typing import Protocol

from kbsync.models import Document, RemoteFile, SourceArticle


class SourceError(RuntimeError):
    """The article source could not be read; nothing has been mutated."""


class StoreError(RuntimeError):
    """A vector-store operation failed."""


class ArticleSource(Protocol):
    def fetch_all(self) -> list[SourceArticle]:
        """Return every published article. Raises SourceError."""
        ...


class KnowledgeStore(Protocol):
    def ensure_store(self, store_id: str | None) -> str:
        """Return an existing store id (validated) or create a new store."""
        ...

    def list_files(self) -> list[RemoteFile]:
        """Every file attached to the store, with its sync attributes."""
        ...

    def upsert(self, doc: Document, replaces: RemoteFile | None) -> str:
        """Upload and index doc; only after it is indexed, remove `replaces`. Returns the new file id.

        On failure the new file is rolled back, `replaces` stays live, and StoreError is raised.
        """
        ...

    def remove(self, remote: RemoteFile) -> None:
        """Detach from the store and delete the file object. Idempotent."""
        ...

    def total_files(self) -> int:
        """Number of completed files in the store (for the run summary)."""
        ...


class RunReporter(Protocol):
    def publish(self, summary: dict) -> str | None:
        """Publish the run summary somewhere linkable; return its URL (or None)."""
        ...
