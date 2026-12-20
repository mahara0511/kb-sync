# kb-sync — OptiBot knowledge sync & assistant

OptiBot answers OptiSigns support questions from the official help center and cites the source articles.

- **Sync job.** Mirrors every Zendesk help-center article as clean Markdown into a **Gemini File Search store**. Each daily run uploads only the articles that are new or changed.
- **Assistant.** Answers through a CLI or a REST API (Swagger UI included) with up to 3 `Article URL:` citations per reply.

**Daily job logs:** <!-- TODO: replace OWNER/REPO --> [GitHub Actions runs](https://github.com/OWNER/REPO/actions/workflows/daily-sync.yml) (each run has a summary table and a `last_run.json` artifact) · **Docs:** [Architecture](docs/ARCHITECTURE.md) · [API spec](docs/API_SPEC.md) · [OpenAPI schema](docs/openapi.json)

![OptiBot answering "How do I add a YouTube video?" with cited URLs](docs/screenshot.png)

## Setup

```bash
cp .env.sample .env          # set GEMINI_API_KEY (aistudio.google.com → Get API key)
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
```

## Run locally

```bash
python main.py --dry-run      # scrape + clean + show the delta (no API key needed)
python main.py                # sync; the first run creates the store and prints STORE_ID → put it in .env
python scripts/ask.py "How do I add a YouTube video?"    # ask OptiBot from the terminal
uvicorn kbsync.api.app:app    # Chat API → Swagger UI at http://127.0.0.1:8000/docs
pytest                        # 84 tests, no network
```

Docker (runs one sync, then exits 0):

```bash
docker build -t kb-sync .
docker run --rm -e API_KEY=... -e STORE_ID=fileSearchStores/... kb-sync main.py
```

Each run ends with a summary line, also written to `last_run.json`:
`SUMMARY {"counts":{"added":2,"updated":1,"skipped":396,"deleted":0,…},"embedding":{"files_embedded":3,"est_chunks_embedded":9,…}}`

## How it works

1. **Scrape.** Reads `GET /api/v2/help_center/en-us/articles.json` with cursor pagination (100 per page), sideloading sections and categories. The API returns only the article body, so there is no navigation or advertising to strip.
2. **Clean.** Converts HTML to Markdown while keeping headings, code blocks, tables, and links (relative, anchor, and absolute).
   - NOTE/TIP callout tables become blockquotes.
   - Embedded videos become links.
   - Image alt text is kept.
   - Every file starts with its title and an `Article URL:` line.
3. **Detect changes.** Each document's `custom_metadata` stores its article id and the SHA-256 of its content. A run compares fresh hashes against that metadata, so the store itself holds the sync state and no extra database or volume is needed. An updated article is uploaded before its old version is deleted, so it never disappears from search.
4. **Upload.** Sends one document per article through `uploadToFileSearchStore` and waits for each indexing operation to finish.

**Chunking.** Gemini white-space chunking with **400 words per chunk and 80 words of overlap** (Gemini's limit is 512 words per chunk).
- Across the help center, an H2 section has a median length of 97 words (90th percentile: 416), so a chunk usually holds a whole section.
- The overlap keeps consecutive steps together.
- The corpus is about 373k words, which makes about 1,270 chunks.
- The uploaded copy adds an `Article URL:` comment after every `##` heading, so chunks from the middle of an article can still be cited.
- Chunk counts in the log are computed locally with the same window formula.

**Assistant.** Gemini `generateContent` with the OptiBot system prompt and the `file_search` tool. Citations come from the grounding metadata, deduplicated and capped at three. The Chat API supports multi-turn conversations, with history in SQLite, plus answer feedback, `GET /healthz`, and `GET /api/v1/runs/latest`.

**Schedule.** The GitHub Actions workflow `.github/workflows/daily-sync.yml` builds the Docker image and runs `main.py` once a day at `0 3 * * *` UTC; it can also be started by hand (`workflow_dispatch`). It needs the repository secret `GEMINI_API_KEY` and the repository variable `STORE_ID`. Each run writes an added/updated/skipped table to the job summary and keeps `last_run.json` as an artifact for 90 days. `ci.yml` runs ruff, pytest and a Docker build on every push.

## Design notes

- Providers sit behind one interface (`kbsync/ports.py`). Setting `PROVIDER=openai` switches to an OpenAI Vector Store adapter.
- `PRUNE=true` removes articles that were deleted upstream. It is off by default.
- Roadmap: streaming responses (SSE), an embeddable chat widget, and a golden-question evaluation in CI.
