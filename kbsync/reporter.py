"""Run artefact publishing. See docs/API_SPEC.md §D1."""

from __future__ import annotations

import json
import logging

import requests

log = logging.getLogger(__name__)

HISTORY_LINES = 90


class NullReporter:
    def publish(self, summary: dict) -> str | None:
        return None


class GistReporter:
    """Overwrites last_run.json and appends to history.jsonl in a public gist. Never raises."""

    def __init__(self, gist_id: str, token: str, session: requests.Session | None = None):
        self.url = f"https://api.github.com/gists/{gist_id}"
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "kb-sync/1.0",
            }
        )

    def _history(self) -> list[str]:
        resp = self.session.get(self.url, timeout=(5, 15))
        resp.raise_for_status()
        file = resp.json().get("files", {}).get("history.jsonl") or {}
        content = file.get("content") or ""
        if file.get("truncated") and file.get("raw_url"):
            content = self.session.get(file["raw_url"], timeout=(5, 15)).text
        return [line for line in content.splitlines() if line.strip()]

    def publish(self, summary: dict) -> str | None:
        compact = {k: v for k, v in summary.items() if k != "items"}
        try:
            history = (self._history() + [json.dumps(compact, separators=(",", ":"))])[-HISTORY_LINES:]
            resp = self.session.patch(
                self.url,
                json={
                    "files": {
                        "last_run.json": {"content": json.dumps(summary, indent=2)},
                        "history.jsonl": {"content": "\n".join(history) + "\n"},
                    }
                },
                timeout=(5, 15),
            )
            resp.raise_for_status()
            url = resp.json().get("html_url")
            log.info("published run artefact %s", url)
            return url
        except Exception as exc:  # reporting must never fail the job
            log.warning("could not publish run artefact: %s", exc)
            return None
