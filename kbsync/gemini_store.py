"""Gemini File Search adapter. Sync state lives in each document's `custom_metadata` (max 20 entries).
Same contract as the OpenAI adapter (kbsync.ports.KnowledgeStore):
add-then-delete replace, rollback on failure.
See docs/API_SPEC.md §C."""

from __future__ import annotations

import io
import logging
import time

from google import genai
from google.genai import errors as genai_errors

from kbsync.models import Document, RemoteFile
from kbsync.ports import StoreError

log = logging.getLogger(__name__)

STORE_DISPLAY_NAME = "kb-sync"
# Markdown is not listed explicitly in the File Search docs; plain text is always accepted and
# whitespace chunking does not depend on the MIME type.
UPLOAD_MIME_TYPE = "text/plain"
LIST_PAGE_SIZE = 20  # API maximum
POLL_TIMEOUT_S = 300
STATE_MAP = {"STATE_ACTIVE": "completed", "STATE_PENDING": "in_progress", "STATE_FAILED": "failed"}
NUMERIC_KEYS = {"pipeline_version", "synced_at"}


def _is_not_found(exc: Exception) -> bool:
    return isinstance(exc, genai_errors.APIError) and getattr(exc, "code", None) == 404


def _metadata_to_dict(entries) -> dict:
    out = {}
    for m in entries or []:
        if getattr(m, "string_value", None) is not None:
            out[m.key] = m.string_value
        elif getattr(m, "numeric_value", None) is not None:
            out[m.key] = m.numeric_value
        elif getattr(m, "string_list_value", None) is not None:
            out[m.key] = list(getattr(m.string_list_value, "values", None) or [])
    return out


def _as_int(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class GeminiStore:
    def __init__(
        self,
        client: genai.Client,
        *,
        chunking_config: dict,
        pipeline_version: int,
        poll_timeout_s: float = POLL_TIMEOUT_S,
        sleep=time.sleep,
        clock=time.time,
    ):
        self.client = client
        self.chunking_config = chunking_config
        self.pipeline_version = pipeline_version
        self.poll_timeout_s = poll_timeout_s
        self._sleep = sleep
        self._clock = clock
        self.store_name: str | None = None

    # --- store ---------------------------------------------------------------------------------

    def ensure_store(self, store_id: str | None) -> str:
        stores = self.client.file_search_stores
        if store_id:
            try:
                stores.get(name=store_id)
            except Exception as exc:
                if _is_not_found(exc):
                    raise StoreError(f"File Search store {store_id} not found (check STORE_ID)") from exc
                raise
            self.store_name = store_id
        else:
            created = stores.create(config={"display_name": STORE_DISPLAY_NAME})
            self.store_name = created.name
            log.warning(
                "Created File Search store %s; set STORE_ID=%s for next runs", created.name, created.name
            )
        return self.store_name

    @property
    def _store(self) -> str:
        if not self.store_name:
            raise StoreError("ensure_store() must be called first")
        return self.store_name

    def total_files(self) -> int:
        store = self.client.file_search_stores.get(name=self._store)
        return int(store.active_documents_count or 0)

    # --- read state ----------------------------------------------------------------------------

    def list_files(self) -> list[RemoteFile]:
        files = []
        pager = self.client.file_search_stores.documents.list(
            parent=self._store, config={"page_size": LIST_PAGE_SIZE}
        )
        for d in pager:
            attrs = _metadata_to_dict(d.custom_metadata)
            state = getattr(d.state, "value", d.state) or "STATE_UNSPECIFIED"
            files.append(
                RemoteFile(
                    file_id=d.name,
                    status=STATE_MAP.get(str(state), "in_progress"),
                    article_id=str(attrs["article_id"]) if attrs.get("article_id") else None,
                    content_hash=attrs.get("content_hash"),
                    pipeline_version=_as_int(attrs.get("pipeline_version")),
                    synced_at=_as_int(attrs.get("synced_at")),
                    attributes={**attrs, "display_name": d.display_name},
                )
            )
        return files

    # --- write ---------------------------------------------------------------------------------

    def _custom_metadata(self, doc: Document) -> list[dict]:
        values = {
            "article_id": doc.article_id,
            "content_hash": doc.content_hash,
            "source_updated_at": doc.updated_at,
            "slug": doc.slug,
            "url": doc.url,
            "title": doc.title,
            "category": doc.category,
            "pipeline_version": self.pipeline_version,
            "synced_at": int(self._clock()),
        }
        entries = []
        for key, value in values.items():
            if value is None or value == "":
                continue
            if key in NUMERIC_KEYS:
                entries.append({"key": key, "numeric_value": value})
            else:
                entries.append({"key": key, "string_value": str(value)})
        return entries

    def _wait(self, operation):
        deadline = self._clock() + self.poll_timeout_s
        delay = 1.0
        while not operation.done:
            if self._clock() >= deadline:
                raise StoreError(f"indexing timed out after {self.poll_timeout_s:.0f}s")
            self._sleep(delay)
            delay = min(delay * 1.5, 10.0)
            operation = self.client.operations.get(operation)
        if operation.error:
            raise StoreError(f"indexing failed: {operation.error}")
        return operation

    def upsert(self, doc: Document, replaces: RemoteFile | None) -> str:
        document_name = None
        try:
            operation = self.client.file_search_stores.upload_to_file_search_store(
                file_search_store_name=self._store,
                file=io.BytesIO(doc.rendition.encode("utf-8")),
                config={
                    "display_name": doc.filename,
                    "mime_type": UPLOAD_MIME_TYPE,
                    "custom_metadata": self._custom_metadata(doc),
                    "chunking_config": self.chunking_config,
                },
            )
            operation = self._wait(operation)
            document_name = getattr(operation.response, "document_name", None)
            if not document_name:
                raise StoreError("upload finished without a document name")
        except Exception as exc:
            log.error("upload failed for %s: %s", doc.slug, exc)
            if document_name:
                self._delete(document_name)
            if isinstance(exc, StoreError):
                raise
            raise StoreError(str(exc)) from exc
        if replaces is not None:
            self.remove(replaces)
        return document_name

    def remove(self, remote: RemoteFile) -> None:
        self._delete(remote.file_id)

    def _delete(self, document_name: str) -> None:
        """force=True: without it the API refuses to delete a document that has chunks. 404 is fine."""
        try:
            self.client.file_search_stores.documents.delete(name=document_name, config={"force": True})
        except Exception as exc:
            if not _is_not_found(exc):
                raise
