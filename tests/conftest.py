"""Shared fakes: an in-memory vector store and article source, so pipeline tests need no network."""

from __future__ import annotations

import itertools

import pytest

from kbsync.models import Document, RemoteFile, SourceArticle
from kbsync.ports import StoreError


def make_article(i: int, body: str = "<p>Body</p>", title: str | None = None) -> SourceArticle:
    return SourceArticle(
        id=str(1000 + i),
        title=title or f"Article {i}",
        url=f"https://kb/hc/a/{1000 + i}",
        body_html=body,
        updated_at="2026-12-01T00:00:00Z",
        category="Cat",
        section="Sec",
    )


def make_doc(article_id: str, content_hash: str = "sha256:x") -> Document:
    return Document(
        article_id=article_id,
        slug=f"s-{article_id}",
        title="t",
        url="u",
        updated_at="",
        category=None,
        markdown="m",
        rendition="r",
        content_hash=content_hash,
        tokens=10,
        est_chunks=1,
    )


class FakeSource:
    def __init__(self, articles: list[SourceArticle]):
        self.articles = articles

    def fetch_all(self) -> list[SourceArticle]:
        return list(self.articles)


class FakeStore:
    """Mimics OpenAIStore semantics: attributes carry the sync state; replace is add-then-delete."""

    def __init__(self, pipeline_version: int = 1):
        self.files: dict[str, RemoteFile] = {}
        self.pipeline_version = pipeline_version
        self.fail_for: set[str] = set()
        self.calls: list[tuple[str, str]] = []
        self._ids = itertools.count(1)
        self._clock = itertools.count(1)

    def ensure_store(self, store_id):
        return store_id or "store_fake"

    def list_files(self):
        return list(self.files.values())

    def total_files(self):
        return sum(1 for f in self.files.values() if f.status == "completed")

    def upsert(self, doc, replaces):
        self.calls.append(("upsert", doc.article_id))
        if doc.article_id in self.fail_for:
            raise StoreError("indexing failed")
        fid = f"file-{next(self._ids)}"
        attrs = {
            "article_id": doc.article_id,
            "content_hash": doc.content_hash,
            "slug": doc.slug,
            "pipeline_version": self.pipeline_version,
            "synced_at": next(self._clock),
        }
        self.files[fid] = RemoteFile(
            fid,
            "completed",
            doc.article_id,
            doc.content_hash,
            self.pipeline_version,
            attrs["synced_at"],
            attrs,
        )
        if replaces:
            self.remove(replaces)
        return fid

    def remove(self, remote):
        self.calls.append(("remove", remote.file_id))
        self.files.pop(remote.file_id, None)


class RecordingReporter:
    def __init__(self):
        self.published: list[dict] = []

    def publish(self, summary):
        self.published.append(summary)
        return "https://gist.example/1"


@pytest.fixture
def fake_store():
    return FakeStore()
