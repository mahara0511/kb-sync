import pytest
import responses

from kbsync.ports import SourceError
from kbsync.scraper import ZendeskSource

BASE = "https://kb.example.com"


def page(articles, next_url=None, sections=(), categories=()):
    return {
        "articles": articles,
        "sections": list(sections),
        "categories": list(categories),
        "meta": {"has_more": bool(next_url)},
        "links": {"next": next_url},
    }


def art(i, draft=False, section_id=10):
    return {
        "id": i,
        "title": f" Title {i} ",
        "html_url": f"{BASE}/hc/en-us/articles/{i}",
        "body": "<p>x</p>",
        "draft": draft,
        "section_id": section_id,
        "updated_at": "2026-12-01T00:00:00Z",
        "label_names": ["a"],
    }


@pytest.fixture
def src():
    return ZendeskSource(BASE, "en-us", sleep=lambda s: None)


@responses.activate
def test_follows_cursor_pages_maps_breadcrumbs_and_drops_drafts(src):
    nxt = f"{BASE}/api/v2/help_center/en-us/articles?page%5Bafter%5D=abc"
    responses.get(
        src.first_page_url,
        json=page(
            [art(1), art(2, draft=True)],
            nxt,
            sections=[{"id": 10, "name": "Media", "category_id": 1}],
            categories=[{"id": 1, "name": "Apps"}],
        ),
    )
    responses.get(nxt, json=page([art(3), art(1)]))  # duplicate id across pages is deduped
    out = src.fetch_all()
    assert [a.id for a in out] == ["1", "3"]
    assert out[0].title == "Title 1" and out[0].category == "Apps" and out[0].section == "Media"
    assert src.pages_fetched == 2 and src.drafts_skipped == 1
    assert responses.calls[0].request.headers["Accept"] == "application/json"  # 415 without it


@responses.activate
def test_retries_429_honouring_retry_after():
    slept = []
    src = ZendeskSource(BASE, sleep=slept.append)
    responses.get(src.first_page_url, status=429, headers={"Retry-After": "3"})
    responses.get(src.first_page_url, json=page([art(1)]))
    assert len(src.fetch_all()) == 1 and slept == [3.0]


@responses.activate
def test_gives_up_after_repeated_5xx(src):
    for _ in range(6):
        responses.get(src.first_page_url, status=503)
    with pytest.raises(SourceError):
        src.fetch_all()


@responses.activate
def test_client_error_is_fatal_without_retry(src):
    responses.get(src.first_page_url, status=404)
    with pytest.raises(SourceError, match="404"):
        src.fetch_all()
    assert len(responses.calls) == 1
