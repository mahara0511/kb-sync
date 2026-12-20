"""One sync run: fetch -> clean -> render -> write -> diff -> apply -> report. Returns the exit code."""

from __future__ import annotations

import json
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path

from kbsync.cleaner import clean
from kbsync.config import MIN_ARTICLES, Config
from kbsync.models import Document, ItemResult, Plan, RemoteFile
from kbsync.ports import ArticleSource, KnowledgeStore, RunReporter, SourceError, StoreError
from kbsync.renderer import TokenCounter, count_tokens, render
from kbsync.sync import plan as make_plan

log = logging.getLogger(__name__)

EXIT_OK, EXIT_FATAL, EXIT_PARTIAL = 0, 1, 2


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_documents(docs: list[Document], output_dir: str) -> None:
    """Write articles/<slug>.md and remove .md files of articles that no longer exist."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    keep = {d.filename for d in docs}
    for doc in docs:
        path = out / doc.filename
        if not path.exists() or path.read_text(encoding="utf-8") != doc.markdown:
            path.write_text(doc.markdown, encoding="utf-8", newline="\n")
    for old in out.glob("*.md"):
        if old.name not in keep:
            old.unlink()


def _apply(plan: Plan, store: KnowledgeStore, concurrency: int) -> list[ItemResult]:
    results: list[ItemResult] = [ItemResult(d.article_id, d.slug, "skipped") for d in plan.skip]
    jobs: list[tuple[Document, RemoteFile | None]] = [(d, None) for d in plan.add] + list(plan.update)

    def upsert(doc: Document, old: RemoteFile | None) -> ItemResult:
        action = "updated" if old else "added"
        try:
            new_id = store.upsert(doc, old)
            return ItemResult(
                doc.article_id,
                doc.slug,
                action,
                old and old.file_id,
                new_id,
                "content changed" if old else "new article",
            )
        except StoreError as exc:
            return ItemResult(doc.article_id, doc.slug, "failed", old and old.file_id, None, str(exc))

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(upsert, d, old) for d, old in jobs]
        for fut in as_completed(futures):
            res = fut.result()
            results.append(res)
            log.info("%-7s %s", res.action, res.slug)

    for remote, action in [(f, "healed") for f in plan.heal] + [(f, "deleted") for f in plan.delete]:
        slug = remote.attributes.get("slug", remote.file_id)
        try:
            store.remove(remote)
            results.append(ItemResult(remote.article_id or "", slug, action, remote.file_id))
        except Exception as exc:
            results.append(
                ItemResult(remote.article_id or "", slug, "failed", remote.file_id, None, str(exc))
            )
        log.info("%-7s %s", action, slug)
    return results


def run(
    cfg: Config,
    source: ArticleSource,
    store: KnowledgeStore | None,
    reporter: RunReporter,
    tokenizer: TokenCounter = count_tokens,
) -> int:
    t0 = time.monotonic()
    summary: dict = {"run_id": str(uuid.uuid4()), "started_at": _now(), "dry_run": cfg.dry_run}
    log.info("run=%s starting (dry_run=%s)", summary["run_id"][:8], cfg.dry_run)

    # 1. fetch ------------------------------------------------------------------------------------
    try:
        articles = source.fetch_all()
    except SourceError as exc:
        log.error("source failed, nothing changed: %s", exc)
        return EXIT_FATAL
    if cfg.max_articles:
        articles = sorted(articles, key=lambda a: a.id)[: cfg.max_articles]
    if len(articles) < MIN_ARTICLES:
        log.error("only %d articles fetched (< %d); refusing to sync", len(articles), MIN_ARTICLES)
        return EXIT_FATAL

    # 2. clean + render + write -------------------------------------------------------------------
    docs = [
        render(
            a,
            clean(a),
            chunk_max=cfg.chunk_max,
            chunk_overlap=cfg.chunk_overlap,
            tokenizer=tokenizer,
        )
        for a in articles
    ]
    write_documents(docs, cfg.output_dir)
    total_tokens, total_chunks = sum(d.tokens for d in docs), sum(d.est_chunks for d in docs)
    log.info(
        "cleaned docs=%d %s=%d est_chunks=%d -> %s/",
        len(docs),
        cfg.chunk_unit,
        total_tokens,
        total_chunks,
        cfg.output_dir,
    )

    # 3. diff -------------------------------------------------------------------------------------
    try:
        store_id = store.ensure_store(cfg.store_id) if store else None
        actual = store.list_files() if store else []
    except Exception as exc:
        log.error("vector store unavailable, nothing changed: %s", exc)
        return EXIT_FATAL
    p = make_plan(docs, actual, pipeline_version=cfg.pipeline_version, prune=cfg.prune)
    log.info(
        "diff add=%d update=%d skip=%d delete=%d heal=%d stale=%d unmanaged=%d",
        len(p.add),
        len(p.update),
        len(p.skip),
        len(p.delete),
        len(p.heal),
        len(p.stale),
        len(p.unmanaged),
    )

    # 4. apply ------------------------------------------------------------------------------------
    if cfg.dry_run or store is None:
        results = [ItemResult(d.article_id, d.slug, "would_add") for d in p.add]
        results += [ItemResult(d.article_id, d.slug, "would_update", r.file_id) for d, r in p.update]
        results += [ItemResult(d.article_id, d.slug, "skipped") for d in p.skip]
    else:
        results = _apply(p, store, cfg.upload_concurrency)

    # 5. report -----------------------------------------------------------------------------------
    count = lambda action: sum(1 for r in results if r.action == action)  # noqa: E731
    embedded = {r.article_id for r in results if r.action in {"added", "updated"}}
    failed = count("failed")
    summary.update(
        finished_at=_now(),
        status="partial" if failed else "success",
        source={
            "articles_fetched": len(articles),
            "drafts_skipped": getattr(source, "drafts_skipped", 0),
            "pages": getattr(source, "pages_fetched", None),
        },
        counts={
            "added": count("added") or count("would_add"),
            "updated": count("updated") or count("would_update"),
            "skipped": count("skipped"),
            "deleted": count("deleted"),
            "failed": failed,
            "duplicates_healed": count("healed"),
            "stale": len(p.stale),
        },
        embedding={
            "files_embedded": len(embedded),
            "est_chunks_embedded": sum(d.est_chunks for d in docs if d.article_id in embedded),
            "store_total_files": store.total_files() if store and not cfg.dry_run else None,
            "est_chunks_total": total_chunks,
            "chunk_unit": cfg.chunk_unit,
            "chunking": cfg.chunking_strategy,
        },
        provider=cfg.provider,
        store_id=store_id,
        duration_s=round(time.monotonic() - t0, 1),
        items=[r.__dict__ for r in results if r.action != "skipped"],
    )
    log.info(
        "SUMMARY %s", json.dumps({k: v for k, v in summary.items() if k != "items"}, separators=(",", ":"))
    )
    if not cfg.dry_run:
        Path(cfg.last_run_path).write_text(json.dumps(summary, indent=2), encoding="utf-8")
        reporter.publish(summary)
    return EXIT_PARTIAL if failed else EXIT_OK
