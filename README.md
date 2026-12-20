# kb-sync: OptiBot knowledge sync & assistant

[![CI](https://github.com/mahara0511/kb-sync/actions/workflows/ci.yml/badge.svg)](https://github.com/mahara0511/kb-sync/actions/workflows/ci.yml)
[![Daily sync](https://github.com/mahara0511/kb-sync/actions/workflows/daily-sync.yml/badge.svg)](https://github.com/mahara0511/kb-sync/actions/workflows/daily-sync.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

Scrapes the OptiSigns help center into Markdown, keeps it in a Gemini File Search store, and answers support questions with cited article URLs.

**Daily job logs:** [GitHub Actions → Daily sync](https://github.com/mahara0511/kb-sync/actions/workflows/daily-sync.yml) · **Design:** [Architecture](docs/ARCHITECTURE.md) · [API spec](docs/API_SPEC.md)

![OptiBot backend (Swagger UI) answering "How do I add a YouTube video?" with a cited Article URL](docs/screenshot.png)

The assistant uses the verbatim OptiBot system prompt and the Gemini `file_search` tool. It is served by the backend API because AI Studio cannot attach a File Search store created through the API.

## 1. Setup

Requires Python 3.12+ and a Gemini API key ([aistudio.google.com](https://aistudio.google.com) → Get API key).

```bash
git clone https://github.com/mahara0511/kb-sync.git && cd kb-sync
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.sample .env                  # then set GEMINI_API_KEY in .env
```

## 2. Sync the articles

```bash
python main.py --dry-run --limit 30  # optional: scrape 30 articles into articles/, no upload, no key needed
python main.py                       # scrape everything and upload to Gemini
```

The first run creates the File Search store and logs `set STORE_ID=fileSearchStores/...`. Put that value in `.env`. Later runs reuse the store and upload only new or changed articles. Every run ends with a log line such as `SUMMARY {"counts":{"added":2,"updated":1,"skipped":396,...}}` and writes the same data to `last_run.json`.

## 3. Run the backend

```bash
uvicorn kbsync.api.app:app           # Swagger UI at http://127.0.0.1:8000/docs
```

```bash
curl -s http://127.0.0.1:8000/api/v1/chat -H "Content-Type: application/json" \
  -d '{"message": "How do I add a YouTube video?"}'
```

The response contains `answer`, up to 3 `citations` (title and URL), and a `conversation_id`. Send that `conversation_id` with the next message to ask a follow-up. Other endpoints: `GET /healthz`, `GET /api/v1/runs/latest`, and `POST /api/v1/messages/{id}/feedback`.

## 4. Run with Docker

```bash
docker build -t kb-sync .
docker run --rm -e API_KEY=<gemini-key> -e STORE_ID=fileSearchStores/<id> kb-sync main.py
```

The container runs one sync and exits with code `0`. Exit code `1` means a configuration or source error. Exit code `2` means some articles failed and will be retried on the next run.

## 5. Daily job (GitHub Actions)

[`.github/workflows/daily-sync.yml`](.github/workflows/daily-sync.yml) builds the image and runs `main.py` every day at 10:00 UTC. To set it up on a fork:

1. **Settings → Secrets and variables → Actions**: add secret `GEMINI_API_KEY` and variable `STORE_ID`.
2. **Actions → Daily sync → Run workflow** to run it now. The schedule takes over after that.
3. Each run shows an added/updated/skipped table on its summary page and keeps two artifacts for 90 days: `last-run-<id>` (the run report, `last_run.json`) and `articles-<id>` (the Markdown corpus from that run).

Example delta run ([log](https://github.com/mahara0511/kb-sync/actions/runs/50602773870)): one article was missing from the store and one was out of date. The run reported `added=1 updated=1 skipped=397`, embedded 2 files (about 5 chunks), and took 11 s. A run with no changes reports `skipped=399`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` / `API_KEY` | — | Gemini key (required, except for `--dry-run`) |
| `STORE_ID` | empty | File Search store; empty means create a new one |
| `MAX_ARTICLES` | `0` (all) | Limit the number of articles (same as `--limit`) |
| `DRY_RUN` | `false` | Scrape and show the diff without uploading |
| `PRUNE` | `false` | Delete documents whose article was removed upstream |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Model used by the assistant |

The full list is in [`.env.sample`](.env.sample).

## Chunking strategy

Each article is uploaded as one document. Gemini then splits it with white-space chunking: **400 words per chunk with 80 words of overlap** (Gemini's limit is 512).
- A help-center section is 97 words at the median and 416 at the 90th percentile, so one chunk usually holds a whole section.
- The overlap keeps step-by-step instructions together across chunk boundaries.
- Before upload, an `Article URL:` line is added under every `##` heading, so any chunk can be cited.
- 399 articles, about 373k words, gives about 1,270 chunks. Each run logs the file and chunk counts.

## Project structure

```
main.py              entry point: one sync run, then exit
kbsync/              scraper, cleaner, renderer, diff, Gemini/OpenAI stores, pipeline, assistant
kbsync/api/          backend API (FastAPI, SQLite chat history)
scripts/             run_summary.py (job summary for GitHub Actions)
articles/            latest scraped Markdown, one <slug>.md per article
tests/               offline unit tests
docs/                architecture, API spec, C4 diagrams
```

## Tests

```bash
pytest          # 86 offline tests (scraper, cleaner, diff, stores, pipeline, API)
ruff check .
```
