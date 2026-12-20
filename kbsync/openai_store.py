"""OpenAI vector store adapter. Sync state lives in each vector-store file's `attributes`.
See docs/API_SPEC.md §C1-C3 and docs/ARCHITECTURE.md §7.2 (add-then-delete replace)."""

from __future__ import annotations

import contextlib
import logging
import time

import openai

from kbsync.models import Document, RemoteFile
from kbsync.ports import StoreError

log = logging.getLogger(__name__)

STORE_NAME = "kb-sync"
POLL_TIMEOUT_S = 300


def _attr_int(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class OpenAIStore:
    def __init__(
        self,
        client: openai.OpenAI,
        *,
        chunking_strategy: dict,
        pipeline_version: int,
        poll_timeout_s: float = POLL_TIMEOUT_S,
        sleep=time.sleep,
        clock=time.time,
    ):
        self.client = client
        self.chunking_strategy = chunking_strategy
        self.pipeline_version = pipeline_version
        self.poll_timeout_s = poll_timeout_s
        self._sleep = sleep
        self._clock = clock
        self.vector_store_id: str | None = None

    # --- store ---------------------------------------------------------------------------------

    def ensure_store(self, vector_store_id: str | None) -> str:
        if vector_store_id:
            try:
                self.client.vector_stores.retrieve(vector_store_id)
            except openai.NotFoundError as exc:
                raise StoreError(f"Vector store {vector_store_id} not found (check VECTOR_STORE_ID)") from exc
            self.vector_store_id = vector_store_id
        else:
            vs = self.client.vector_stores.create(
                name=STORE_NAME,
                metadata={"owner": STORE_NAME, "pipeline_version": str(self.pipeline_version)},
            )
            self.vector_store_id = vs.id
            log.warning("Created vector store %s; set STORE_ID=%s for next runs", vs.id, vs.id)
        return self.vector_store_id

    def total_files(self) -> int:
        vs = self.client.vector_stores.retrieve(self._vs)
        return vs.file_counts.completed

    @property
    def _vs(self) -> str:
        if not self.vector_store_id:
            raise StoreError("ensure_store() must be called first")
        return self.vector_store_id

    # --- read state ----------------------------------------------------------------------------

    def list_files(self) -> list[RemoteFile]:
        files = []
        for f in self.client.vector_stores.files.list(vector_store_id=self._vs, limit=100):
            attrs = dict(f.attributes or {})
            files.append(
                RemoteFile(
                    file_id=f.id,
                    status=f.status,
                    article_id=str(attrs["article_id"]) if attrs.get("article_id") else None,
                    content_hash=attrs.get("content_hash"),
                    pipeline_version=_attr_int(attrs.get("pipeline_version")),
                    synced_at=_attr_int(attrs.get("synced_at")),
                    attributes=attrs,
                )
            )
        return files

    # --- write ---------------------------------------------------------------------------------

    def _attributes(self, doc: Document) -> dict:
        attrs = {
            "article_id": doc.article_id,
            "content_hash": doc.content_hash,
            "source_updated_at": doc.updated_at,
            "slug": doc.slug[:512],
            "url": doc.url[:512],
            "pipeline_version": self.pipeline_version,
            "synced_at": int(self._clock()),
        }
        if doc.category:
            attrs["category"] = doc.category[:512]
        return attrs

    def _wait_indexed(self, file_id: str) -> None:
        deadline = self._clock() + self.poll_timeout_s
        delay = 1.0
        while True:
            vf = self.client.vector_stores.files.retrieve(file_id, vector_store_id=self._vs)
            if vf.status == "completed":
                return
            if vf.status in {"failed", "cancelled"}:
                err = getattr(vf, "last_error", None)
                raise StoreError(f"indexing {vf.status}: {getattr(err, 'message', err)}")
            if self._clock() >= deadline:
                raise StoreError(f"indexing timed out after {self.poll_timeout_s:.0f}s")
            self._sleep(delay)
            delay = min(delay * 1.5, 10.0)

    def upsert(self, doc: Document, replaces: RemoteFile | None) -> str:
        uploaded = self.client.files.create(
            file=(doc.filename, doc.rendition.encode("utf-8"), "text/markdown"), purpose="assistants"
        )
        try:
            self.client.vector_stores.files.create(
                vector_store_id=self._vs,
                file_id=uploaded.id,
                attributes=self._attributes(doc),
                chunking_strategy=self.chunking_strategy,
            )
            self._wait_indexed(uploaded.id)
        except Exception as exc:
            log.error("upload failed for %s: %s (rolling back %s)", doc.slug, exc, uploaded.id)
            self._delete(uploaded.id)
            raise StoreError(str(exc)) from exc
        if replaces is not None:
            self.remove(replaces)
        return uploaded.id

    def remove(self, remote: RemoteFile) -> None:
        self._delete(remote.file_id)

    def _delete(self, file_id: str) -> None:
        """Detach then delete the file object; 404s are fine (idempotent)."""
        with contextlib.suppress(openai.NotFoundError):
            self.client.vector_stores.files.delete(file_id, vector_store_id=self._vs)
        with contextlib.suppress(openai.NotFoundError):
            self.client.files.delete(file_id)
