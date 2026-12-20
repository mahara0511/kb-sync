import pytest

from kbsync.models import SourceArticle
from kbsync.renderer import build_rendition, content_hash, estimate_chunks, render, slugify


def test_slugify_ascii_stable_and_unique_by_id():
    assert slugify("How to Add a YouTube Video?", "42") == "how-to-add-a-youtube-video-42"
    assert slugify("Using the Japan Transit App / 日本語", "7") == "using-the-japan-transit-app-7"
    assert slugify("!!!", "9") == "article-9"


def test_slugify_truncates_on_word_boundary():
    slug = slugify("word " * 40, "1")
    assert len(slug) <= 80 + 2 and slug.endswith("-1") and "--" not in slug


def test_rendition_adds_breadcrumb_after_h2_but_not_inside_code():
    md = "# T\n\n## Step 1\ntext\n```\n## not a heading\n```\n### Sub\n## Step 2\n"
    out = build_rendition(md, "T", "https://u")
    crumb = "<!-- Article: T | Article URL: https://u -->"
    assert out.count(crumb) == 2
    assert f"## Step 1\n{crumb}\n" in out and f"## Step 2\n{crumb}\n" in out
    assert f"## not a heading\n{crumb}" not in out


def test_content_hash_is_stable_and_sensitive():
    assert content_hash("a") == content_hash("a")
    assert content_hash("a") != content_hash("a ")
    assert content_hash("a").startswith("sha256:")


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [(0, 0), (1, 1), (800, 1), (801, 2), (1400, 2), (1401, 3), (7612, 13)],
)
def test_estimate_chunks_static_800_200(tokens, expected):
    assert estimate_chunks(tokens, 800, 200) == expected


def test_render_builds_document_with_injected_tokenizer():
    art = SourceArticle(
        id="5", title="Title", url="https://u/5", body_html="", updated_at="2026-01-01", category="Cat"
    )
    doc = render(art, "# Title\n\n## A\nx\n", chunk_max=800, chunk_overlap=200, tokenizer=lambda s: 900)
    assert doc.slug == "title-5" and doc.filename == "title-5.md"
    assert doc.tokens == 900 and doc.est_chunks == 2
    assert doc.markdown == "# Title\n\n## A\nx\n"
    assert "Article URL: https://u/5" in doc.rendition
    assert doc.content_hash == content_hash(doc.rendition)
