"""Domain data shapes passed between modules (see docs/API_SPEC.md §E)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SourceArticle:
    """One published article as returned by the source (Zendesk)."""

    id: str
    title: str
    url: str
    body_html: str
    updated_at: str
    category: str | None = None
    section: str | None = None
    labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class Document:
    """A normalized article, ready to be written to disk and uploaded."""

    article_id: str
    slug: str
    title: str
    url: str
    updated_at: str
    category: str | None
    markdown: str  # clean file content (what humans read: articles/<slug>.md)
    rendition: str  # bytes actually uploaded (markdown + per-section citation breadcrumbs)
    content_hash: str  # "sha256:<hex>" of rendition
    tokens: int
    est_chunks: int

    @property
    def filename(self) -> str:
        return f"{self.slug}.md"


@dataclass(frozen=True)
class RemoteFile:
    """A file currently attached to the vector store, with the sync state kept in its attributes."""

    file_id: str
    status: str  # in_progress | completed | failed | cancelled
    article_id: str | None = None
    content_hash: str | None = None
    pipeline_version: int | None = None
    synced_at: int | None = None
    attributes: dict = field(default_factory=dict, compare=False)


@dataclass
class Plan:
    """Result of diffing desired documents against the vector store's current files."""

    add: list[Document] = field(default_factory=list)
    update: list[tuple[Document, RemoteFile]] = field(default_factory=list)
    skip: list[Document] = field(default_factory=list)
    delete: list[RemoteFile] = field(default_factory=list)  # article gone upstream and PRUNE on
    heal: list[RemoteFile] = field(default_factory=list)  # duplicate files for one article
    stale: list[RemoteFile] = field(default_factory=list)  # article gone upstream, PRUNE off (logged only)
    unmanaged: list[RemoteFile] = field(default_factory=list)  # no article_id attribute: never touched

    @property
    def has_changes(self) -> bool:
        return bool(self.add or self.update or self.delete or self.heal)


@dataclass(frozen=True)
class ItemResult:
    article_id: str
    slug: str
    action: str  # added | updated | skipped | deleted | healed | failed
    old_file_id: str | None = None
    new_file_id: str | None = None
    reason: str = ""
