# kb-sync: OptiBot knowledge sync & assistant

[![CI](https://github.com/mahara0511/kb-sync/actions/workflows/ci.yml/badge.svg)](https://github.com/mahara0511/kb-sync/actions/workflows/ci.yml)

Scrapes the OptiSigns help center into Markdown, keeps it in a Gemini File Search store, and answers support questions with cited article URLs.

**Daily job logs:** [last run report + history (Gist)](https://gist.github.com/mahara0511/6e6f36ea34a10e9ec6e044e4332c580e) · **Design:** [Architecture](docs/ARCHITECTURE.md) · [API spec](docs/API_SPEC.md)

![OptiBot backend (Swagger UI) answering "How do I add a YouTube video?" with a cited Article URL](docs/screenshot.png)

The assistant uses the verbatim OptiBot system prompt and the Gemini `file_search` tool. It runs in the backend API because AI Studio cannot attach a File Search store created through the API.

## Setup

Requires Python 3.12+ and a Gemini API key ([aistudio.google.com](https://aistudio.google.com) → Get API key).

```bash
git clone https://github.com/mahara0511/kb-sync.git && cd kb-sync
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.sample .env                                  # set GEMINI_API_KEY; all options are documented there
```

## Run locally

```bash
python main.py --dry-run --limit 30   # scrape 30 articles into articles/, no upload, no key needed
python main.py                        # full sync; the first run creates the store and logs STORE_ID → put it in .env
uvicorn kbsync.api.app:app            # backend API, Swagger UI at http://127.0.0.1:8000/docs
curl -s http://127.0.0.1:8000/api/v1/chat -H "Content-Type: application/json" \
  -d '{"message": "How do I add a YouTube video?"}'
pytest                                # 84 offline tests
```

Each sync uploads only new or changed articles and ends with `SUMMARY {"counts":{"added":…,"updated":…,"skipped":…}}`. The same data is written to `last_run.json`.

**Docker** runs one sync and exits with `0`. Exit code `1` means a config or source error. Exit code `2` means some articles failed and will be retried on the next run.

```bash
docker build -t kb-sync .
docker run --rm -e API_KEY=<gemini-key> -e STORE_ID=fileSearchStores/<id> kb-sync main.py
docker run --rm -p 8000:8000 --env-file .env kb-sync -m uvicorn kbsync.api.app:app --host 0.0.0.0   # backend API
```

## Daily job

An Ubuntu VM runs the sync once a day with system cron: `10 10 * * *` UTC calls [`deploy/run.sh`](deploy/run.sh). The script pulls `main`, rebuilds the image (cached), and runs `docker run --env-file .env kb-sync main.py`. Logs go to `~/kb-sync/logs/sync.log`, one block per run tagged `trigger=cron` or `trigger=manual`. Each run publishes its report to a [public Gist](https://gist.github.com/mahara0511/6e6f36ea34a10e9ec6e044e4332c580e): `last_run.json` holds the latest added/updated/skipped counts and `history.jsonl` keeps the last 90 runs.

Setup on a VM: clone into `~/kb-sync`, create `.env` (`GEMINI_API_KEY`, `STORE_ID`, `GIST_ID`, and `GITHUB_TOKEN` with the `gist` scope only), then `(crontab -l 2>/dev/null; cat deploy/crontab) | crontab -`.

Example delta run ([log](https://github.com/mahara0511/kb-sync/actions/runs/50602773870), same image on a GitHub runner during testing): one article was missing from the store and one was outdated, so the run reported `added=1 updated=1 skipped=397` and embedded 2 files (about 5 chunks) in 11 s. A run with no changes reports `skipped=399`.

## Chunking strategy

Each article is one document. Gemini splits it with white-space chunking: **400 words per chunk, 80 words of overlap** (the limit is 512).
- A help-center section is 97 words at the median and 416 at the 90th percentile, so one chunk usually holds a whole section.
- The overlap keeps step-by-step instructions together across chunk boundaries.
- An `Article URL:` line is added under every `##` heading before upload, so any chunk can be cited.
- 399 articles (about 373k words) make about 1,270 chunks. Every run logs the file and chunk counts.
