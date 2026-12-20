"""Clean Markdown -> Document: slug, upload rendition, content hash, token / chunk estimates."""

from __future__ import annotations

import hashlib
import logging
import math
import re
import unicodedata
from collections.abc import Callable
from functools import lru_cache

from kbsync.models import Document, SourceArticle

log = logging.getLogger(__name__)

SLUG_MAX_CHARS = 80
_FENCE = re.compile(r"^\s*(```|~~~)")

TokenCounter = Callable[[str], int]


def slugify(title: str, article_id: str) -> str:
    """`How to Add a YouTube Video?` + 123 -> `how-to-add-a-youtube-video-123` (ASCII, stable, unique)."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")
    if len(base) > SLUG_MAX_CHARS:
        base = base[:SLUG_MAX_CHARS].rsplit("-", 1)[0]
    return f"{base or 'article'}-{article_id}"


def build_rendition(markdown: str, title: str, url: str) -> str:
    """What is uploaded: the clean document plus a citation breadcrumb after every `## ` heading,
    so chunks cut from the middle of a long article still carry its `Article URL:`."""
    crumb = f"<!-- Article: {title} | Article URL: {url} -->"
    out, in_fence = [], False
    for line in markdown.split("\n"):
        out.append(line)
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and line.startswith("## "):
            out.append(crumb)
    return "\n".join(out)


def content_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def estimate_chunks(tokens: int, max_tokens: int, overlap: int) -> int:
    """Fixed-window chunking (Gemini white-space / OpenAI static): windows of `max_tokens` units
    advancing by `max_tokens - overlap`."""
    if tokens <= 0:
        return 0
    if tokens <= max_tokens:
        return 1
    return 1 + math.ceil((tokens - max_tokens) / (max_tokens - overlap))


def count_words(text: str) -> int:
    """Gemini white-space chunking counts whitespace-separated words."""
    return len(text.split())


@lru_cache(maxsize=1)
def _encoding():
    import tiktoken

    return tiktoken.get_encoding("o200k_base")


def count_tokens(text: str) -> int:
    """Token count with the tokenizer family OpenAI embeddings use; ~4 chars/token if unavailable."""
    try:
        return len(_encoding().encode(text, disallowed_special=()))
    except Exception as exc:  # offline and no cached BPE file
        log.warning("tiktoken unavailable (%s); estimating tokens as chars/4", exc)
        return max(1, len(text) // 4)


def render(
    article: SourceArticle,
    markdown: str,
    *,
    chunk_max: int = 400,
    chunk_overlap: int = 80,
    tokenizer: TokenCounter = count_tokens,
) -> Document:
    rendition = build_rendition(markdown, article.title, article.url)
    tokens = tokenizer(rendition)
    return Document(
        article_id=article.id,
        slug=slugify(article.title, article.id),
        title=article.title,
        url=article.url,
        updated_at=article.updated_at,
        category=article.category,
        markdown=markdown,
        rendition=rendition,
        content_hash=content_hash(rendition),
        tokens=tokens,
        est_chunks=estimate_chunks(tokens, chunk_max, chunk_overlap),
    )
