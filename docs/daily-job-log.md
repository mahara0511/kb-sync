# Daily job log (VM excerpt)

Verbatim excerpt from the Ubuntu VM that runs the daily sync: the first scheduled run on 2026-12-20. The full log is in `~/kb-sync/logs/sync.log` on the VM, which is not publicly reachable.

## Schedule (`crontab -l`, VM timezone UTC)

```
10 10 * * * KB_TRIGGER=cron $HOME/kb-sync/deploy/run.sh >> $HOME/kb-sync/logs/sync.log 2>&1
```

## Cron daemon (`journalctl -u cron`): the system started the job, nobody ran it by hand

```
Dec 20 10:10:01 ubuntu CRON[1683987]: (ubuntu) CMD (KB_TRIGGER=cron $HOME/kb-sync/deploy/run.sh >> $HOME/kb-sync/logs/sync.log 2>&1)
```

## Job log (`~/kb-sync/logs/sync.log`)

```
===== 2026-12-20T10:10:01Z run start trigger=cron =====
2026-12-20T10:10:03Z image up to date at e1ce0fb
2026-12-20T10:10:05Z INFO  run=31b4bb44 starting (dry_run=False)
2026-12-20T10:10:08Z INFO  fetched articles=399 drafts_skipped=0 pages=4
2026-12-20T10:10:12Z INFO  cleaned docs=399 words=373265 est_chunks=1271 -> /out/articles/
2026-12-20T10:10:23Z INFO  diff add=0 update=0 skip=399 delete=0 heal=0 stale=0 unmanaged=0
2026-12-20T10:10:23Z INFO  SUMMARY {"run_id":"31b4bb44-9975-4a92-9b6e-d287273ddbe8","started_at":"2026-12-20T10:10:05Z","dry_run":false,"finished_at":"2026-12-20T10:10:23Z","status":"success","source":{"articles_fetched":399,"drafts_skipped":0,"pages":4},"counts":{"added":0,"updated":0,"skipped":399,"deleted":0,"failed":0,"duplicates_healed":0,"stale":0},"embedding":{"files_embedded":0,"est_chunks_embedded":0,"store_total_files":399,"est_chunks_total":1271,"chunk_unit":"words","chunking":{"white_space_config":{"max_tokens_per_chunk":400,"max_overlap_tokens":80}}},"provider":"gemini","store_id":"fileSearchStores/kbsync-9yx4dydfipa4","duration_s":18.3}
===== 2026-12-20T10:10:23Z run end trigger=cron exit=0 =====
```

## Run report (`~/kb-sync/logs/last_run.json`)

```json
{
  "run_id": "31b4bb44-9975-4a92-9b6e-d287273ddbe8",
  "started_at": "2026-12-20T10:10:05Z",
  "dry_run": false,
  "finished_at": "2026-12-20T10:10:23Z",
  "status": "success",
  "source": {
    "articles_fetched": 399,
    "drafts_skipped": 0,
    "pages": 4
  },
  "counts": {
    "added": 0,
    "updated": 0,
    "skipped": 399,
    "deleted": 0,
    "failed": 0,
    "duplicates_healed": 0,
    "stale": 0
  },
  "embedding": {
    "files_embedded": 0,
    "est_chunks_embedded": 0,
    "store_total_files": 399,
    "est_chunks_total": 1271,
    "chunk_unit": "words",
    "chunking": {
      "white_space_config": {
        "max_tokens_per_chunk": 400,
        "max_overlap_tokens": 80
      }
    }
  },
  "provider": "gemini",
  "store_id": "fileSearchStores/kbsync-9yx4dydfipa4",
  "duration_s": 18.3,
  "items": []
}
```

A run that found changes reports them the same way, for example `added=1 updated=1 skipped=397` ([log of that run](https://github.com/mahara0511/kb-sync/actions/runs/50602773870), same image on a GitHub runner during testing).
