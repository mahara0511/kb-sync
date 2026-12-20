"""Pure diff: desired documents vs. files currently in the vector store -> Plan.

Rules (docs/API_SPEC.md §C3):
- no remote file for the article            -> add
- hash or pipeline_version differs          -> update
- remote file not `completed`               -> update (re-upload)
- same hash and version, completed          -> skip
- several files share one article_id        -> keep the best one, the rest -> heal (delete)
- remote article gone upstream              -> delete if prune else stale (logged only)
- remote file without our article_id attr   -> unmanaged (never touched)
"""

from __future__ import annotations

from collections import defaultdict

from kbsync.models import Document, Plan, RemoteFile


def _keeper_rank(f: RemoteFile) -> tuple:
    return (f.status == "completed", f.synced_at or 0, f.file_id)


def plan(
    desired: list[Document],
    actual: list[RemoteFile],
    *,
    pipeline_version: int,
    prune: bool = False,
) -> Plan:
    result = Plan()
    by_article: dict[str, list[RemoteFile]] = defaultdict(list)
    for f in actual:
        if f.article_id:
            by_article[f.article_id].append(f)
        else:
            result.unmanaged.append(f)

    current: dict[str, RemoteFile] = {}
    for article_id, files in by_article.items():
        files = sorted(files, key=_keeper_rank, reverse=True)
        current[article_id] = files[0]
        result.heal.extend(files[1:])

    wanted = set()
    for doc in sorted(desired, key=lambda d: d.article_id):
        wanted.add(doc.article_id)
        remote = current.get(doc.article_id)
        if remote is None:
            result.add.append(doc)
        elif (
            remote.status != "completed"
            or remote.content_hash != doc.content_hash
            or remote.pipeline_version != pipeline_version
        ):
            result.update.append((doc, remote))
        else:
            result.skip.append(doc)

    for article_id, remote in sorted(current.items()):
        if article_id not in wanted:
            (result.delete if prune else result.stale).append(remote)
    return result
