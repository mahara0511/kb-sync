"""Render last_run.json as Markdown for the GitHub Actions job summary (stdlib only).

python scripts/run_summary.py out/last_run.json >> "$GITHUB_STEP_SUMMARY"
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MAX_ITEMS = 50


def render(summary: dict) -> str:
    counts = summary.get("counts", {})
    emb = summary.get("embedding", {})
    src = summary.get("source", {})
    status = summary.get("status", "unknown")
    icon = {"success": "✅", "partial": "⚠️"}.get(status, "❌")
    lines = [
        f"## {icon} OptiBot sync: {status}" + (" (dry run)" if summary.get("dry_run") else ""),
        "",
        "| Added | Updated | Skipped | Deleted | Failed |",
        "|---:|---:|---:|---:|---:|",
        "| {added} | {updated} | {skipped} | {deleted} | {failed} |".format(
            **{k: counts.get(k, 0) for k in ("added", "updated", "skipped", "deleted", "failed")}
        ),
        "",
        f"- **Articles fetched:** {src.get('articles_fetched', '?')} ({src.get('pages', '?')} pages)",
        f"- **Files embedded this run:** {emb.get('files_embedded', 0)}"
        f" (~{emb.get('est_chunks_embedded', 0)} chunks)",
        f"- **Store total:** {emb.get('store_total_files', '?')} documents"
        f" (~{emb.get('est_chunks_total', '?')} chunks, unit: {emb.get('chunk_unit', '?')})",
        f"- **Store:** `{summary.get('store_id')}` · **Provider:** {summary.get('provider')}"
        f" · **Duration:** {summary.get('duration_s')} s",
    ]
    items = summary.get("items") or []
    if items:
        lines += ["", "| Action | Article | Reason |", "|---|---|---|"]
        lines += [
            f"| {i.get('action')} | `{i.get('slug')}` | {i.get('reason') or ''} |" for i in items[:MAX_ITEMS]
        ]
        if len(items) > MAX_ITEMS:
            lines.append(f"\n…and {len(items) - MAX_ITEMS} more (see the `last_run.json` artifact).")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    path = Path(argv[1] if len(argv) > 1 else "last_run.json")
    if not path.exists():
        print("## ❌ OptiBot sync: no run report\n\nThe job failed before writing `last_run.json`.")
        return 0
    print(render(json.loads(path.read_text(encoding="utf-8"))), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
