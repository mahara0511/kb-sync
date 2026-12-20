"""Zendesk Help Center API client (public KB, no auth). See docs/API_SPEC.md §B1."""

from __future__ import annotations

import logging
import random
import time

import requests

from kbsync.models import SourceArticle
from kbsync.ports import SourceError

log = logging.getLogger(__name__)

USER_AGENT = "kb-sync/1.0"
PAGE_SIZE = 100
MAX_PAGES = 50  # runaway guard: ~5,000 articles
MAX_RETRIES = 5
TIMEOUT = (5, 30)  # connect, read


class ZendeskSource:
    def __init__(
        self,
        base_url: str,
        locale: str = "en-us",
        session: requests.Session | None = None,
        sleep=time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self.locale = locale
        self.session = session or requests.Session()
        # Zendesk answers 415 when Accept is missing.
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        self._sleep = sleep
        self.pages_fetched = 0
        self.drafts_skipped = 0

    @property
    def first_page_url(self) -> str:
        return (
            f"{self.base_url}/api/v2/help_center/{self.locale}/articles.json"
            f"?page%5Bsize%5D={PAGE_SIZE}&include=sections,categories"
        )

    def _get(self, url: str) -> dict:
        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = self.session.get(url, timeout=TIMEOUT)
            except requests.RequestException as exc:
                if attempt == MAX_RETRIES:
                    raise SourceError(f"Zendesk unreachable: {exc}") from exc
                self._backoff(attempt, reason=type(exc).__name__)
                continue
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == MAX_RETRIES:
                    break
                retry_after = resp.headers.get("Retry-After")
                self._backoff(attempt, reason=str(resp.status_code), retry_after=retry_after)
                continue
            raise SourceError(f"Zendesk returned {resp.status_code} for {url}")
        raise SourceError(f"Zendesk still failing after {MAX_RETRIES} retries: {url}")

    def _backoff(self, attempt: int, reason: str, retry_after: str | None = None) -> None:
        if retry_after and retry_after.isdigit():
            delay = float(retry_after)
        else:
            delay = min(2**attempt, 30) + random.uniform(0, 0.5)
        log.warning("Zendesk %s, retrying in %.1fs (attempt %d)", reason, delay, attempt + 1)
        self._sleep(delay)

    def fetch_all(self) -> list[SourceArticle]:
        url: str | None = self.first_page_url
        raw: dict[int, dict] = {}
        sections: dict[int, dict] = {}
        categories: dict[int, dict] = {}
        self.pages_fetched = 0
        while url:
            if self.pages_fetched >= MAX_PAGES:
                raise SourceError(f"More than {MAX_PAGES} pages; refusing to continue")
            data = self._get(url)
            self.pages_fetched += 1
            for a in data.get("articles", []):
                raw[a["id"]] = a  # dedupe by id
            sections.update({s["id"]: s for s in data.get("sections", [])})
            categories.update({c["id"]: c for c in data.get("categories", [])})
            has_more = data.get("meta", {}).get("has_more", False)
            url = data.get("links", {}).get("next") if has_more else None

        articles = []
        drafts = 0
        for a in raw.values():
            if a.get("draft"):
                drafts += 1
                continue
            section = sections.get(a.get("section_id"), {})
            category = categories.get(section.get("category_id"), {})
            articles.append(
                SourceArticle(
                    id=str(a["id"]),
                    title=(a.get("title") or "").strip(),
                    url=a["html_url"],
                    body_html=a.get("body") or "",
                    updated_at=a.get("updated_at") or "",
                    category=category.get("name"),
                    section=section.get("name"),
                    labels=tuple(a.get("label_names") or ()),
                )
            )
        self.drafts_skipped = drafts
        log.info("fetched articles=%d drafts_skipped=%d pages=%d", len(articles), drafts, self.pages_fetched)
        return articles
