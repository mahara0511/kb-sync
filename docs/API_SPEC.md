# OptiBot — API Specification

> Every interface the system exposes or consumes, at contract level: endpoint, parameters, the response fields we actually rely on, errors, retry policy, and the SDK call we use.
> Architecture context: [ARCHITECTURE.md](ARCHITECTURE.md).
> SDKs: `google-genai` 3.12, `openai` 3.74, FastAPI 0.168.

## Index

| # | Interface | Direction | Used by |
|---|---|---|---|
| A | Sync Job runtime contract (env, CLI, exit codes, output) | exposed | VM cron (`deploy/run.sh`), `docker run` |
| B1 | Zendesk: list articles | consumed | scraper |
| B2 | Zendesk: show article (conditional GET) | consumed | scraper (optional) |
| C1 | Gemini File Search stores: create / get | consumed | `GeminiStore` (bootstrap, totals) |
| C2 | Gemini: upload to store + poll operation | consumed | `GeminiStore.upsert` |
| C3 | Gemini documents: list / delete | consumed | diff engine, `GeminiStore.remove` |
| C4 | Gemini `generateContent` + `file_search` | consumed | `kbsync/assistant.py` (backend) |
| C5 | OpenAI Files + Vector Stores (alternative adapter) | consumed | `OpenAIStore` (`PROVIDER=openai`) |
| D1 | GitHub Gists: update | consumed | reporter |
| E | Internal Python ports (interfaces between modules) | internal | all modules, tests |
| F | OptiBot Backend API — FastAPI, Swagger UI at `/docs`, schema [openapi.json](openapi.json) | exposed | Chat Widget, integrations |
| G | Cross-cutting: retries, timeouts, errors, security | — | all |

---

## A. Sync Job runtime contract

### A.1 Invocation

```bash
docker build -t kb-sync .
docker run --rm -e API_KEY=... kb-sync main.py               # single run
docker run --rm --env-file .env kb-sync                       # typical
python main.py --dry-run --limit 40                            # local, no key needed
uvicorn kbsync.api.app:app                                    # backend API (assistant)
```

### A.2 Configuration

| Env var | CLI flag | Required | Default | Notes |
|---|---|---|---|---|
| `PROVIDER` | `--provider` | – | `gemini` | `gemini` \| `openai` |
| `GEMINI_API_KEY` / `GOOGLE_API_KEY` / `API_KEY` | — | ✔ (gemini) | — | First non-empty wins in that order. Never logged |
| `OPENAI_API_KEY` / `API_KEY` | — | ✔ (openai) | — | |
| `STORE_ID` (alias `VECTOR_STORE_ID`) | `--store` | – | — | Absent → create a store and print its id. Gemini: `fileSearchStores/…` |
| `GEMINI_MODEL` | — | – | `gemini-3.5-flash-lite` | Model the backend uses to answer questions |
| `ZENDESK_BASE_URL` | — | – | `https://support.optisigns.com` | |
| `ZENDESK_LOCALE` | — | – | `en-us` | |
| `MAX_ARTICLES` | `--limit` | – | `0` (= all) | Must be ≥30 if set; otherwise config error |
| `OUTPUT_DIR` | `--out` | – | `articles` | Where `<slug>.md` are written |
| `CHUNK_MAX` / `CHUNK_OVERLAP` | — | – | gemini `400`/`80` words · openai `800`/`200` tokens | gemini max 50–512 · openai 100–4096 · overlap ≤ max/2 |
| `PIPELINE_VERSION` | — | – | `1` | Change → every article treated as updated |
| `UPLOAD_CONCURRENCY` | — | – | `4` | |
| `PRUNE` | `--prune` | – | `false` | Delete store documents whose article disappeared |
| `DRY_RUN` | `--dry-run` | – | `false` | Compute and log the delta, mutate nothing; without `STORE_ID` it runs fully offline |
| `GIST_ID` + `GITHUB_TOKEN` | — | – | — | Both set → publish run artefact; else skipped |
| `LOG_LEVEL` | `-v` | – | `INFO` | |

### A.3 Exit codes

| Code | Meaning | Mutations done? |
|---|---|---|
| `0` | Success, including "no changes" | yes (delta only) |
| `1` | Fatal before mutation: bad config, store not found / auth error, Zendesk unreachable, <30 articles | none |
| `2` | Partial: ≥1 item failed; the rest were applied | partial, safe (ARCHITECTURE §7.2) |

### A.4 Outputs
- `articles/<slug>.md`: clean Markdown, slug = `kebab(title)[:80]-<article_id>`; files of vanished articles are removed.
- stdout: log lines (UTC) and one `SUMMARY {json}` line.
- Gist: `last_run.json` (overwritten), `history.jsonl` (one line appended per run, last 90 kept).

```jsonc
// RunSummary (SUMMARY line and last_run.json)
{
  "run_id": "4f1c2e1a-…",
  "started_at": "2026-12-21T10:00:01Z",
  "finished_at": "2026-12-21T10:00:32Z",
  "dry_run": false,
  "status": "success",               // success | partial
  "source": { "articles_fetched": 399, "drafts_skipped": 0, "pages": 4 },
  "counts": { "added": 2, "updated": 1, "skipped": 396, "deleted": 0, "failed": 0, "duplicates_healed": 0, "stale": 0 },
  "embedding": { "files_embedded": 3, "est_chunks_embedded": 9, "store_total_files": 399, "est_chunks_total": 1271,
                 "chunk_unit": "words",
                 "chunking": { "white_space_config": { "max_tokens_per_chunk": 400, "max_overlap_tokens": 80 } } },
  "provider": "gemini",
  "store_id": "fileSearchStores/kb-sync-abc",
  "duration_s": 30.2,
  "items": [ { "article_id": "58353855836307", "slug": "how-to-use-trash-…", "action": "updated",
               "old_file_id": "fileSearchStores/…/documents/a", "new_file_id": "fileSearchStores/…/documents/b",
               "reason": "content changed" } ]
}
```

---

## B. Zendesk Help Center API (source)

Base: `https://support.optisigns.com/api/v2/help_center` · Auth: **none** (public KB) · Format: JSON
`/incremental/articles.json` returns **401**, so change detection is ours (hash diff).

### B1. List articles

```
GET /{locale}/articles.json?page[size]=100&include=sections,categories
User-Agent: kb-sync/1.0
Accept: application/json        ← required: the API answers 415 without it
```

| Param | Value | Why |
|---|---|---|
| `page[size]` | `100` (max) | Cursor pagination → 4 requests for 399 articles |
| `include` | `sections,categories` | Sideload breadcrumb data, avoids 2 extra endpoints |
| `sort_by` | (default `position`) | Order irrelevant; we key by `id` |

Use `curl -g` (or URL-encode `%5B %5D`) when testing by hand: curl treats `[]` as glob characters.

**Response (fields we use)**

```jsonc
{
  "articles": [{
    "id": 58353855836307,                         // int64 → stored as string
    "html_url": "https://support.optisigns.com/hc/en-us/articles/58353855836307-How-to-Use-Trash-…",
    "title": "How to Use Trash to Restore Deleted Content",
    "body": "<h3 …>…</h3><ul>…",                  // HTML, avg ~14k chars, max ~49k
    "draft": false,                               // dropped if true
    "section_id": 26319069331219,
    "updated_at": "2026-12-11T18:06:45Z",         // logged, not used for diff
    "label_names": ["schedules", "trash", "…"]
  }],
  "sections":   [{ "id": 26319069331219, "name": "…", "category_id": 123 }],
  "categories": [{ "id": 123, "name": "Create & Manage Contents" }],
  "meta":  { "has_more": true, "after_cursor": "aQAAAA…" },
  "links": { "next": "https://…/articles?page%5Bafter%5D=…&page%5Bsize%5D=100" }
}
```

**Loop:** `url = first; while url: r = GET(url); …; url = r.links.next if r.meta.has_more else None`
**Guards:** stop after 50 pages · dedupe by `id` · exit 1 if total < 30.

| Status | Handling |
|---|---|
| 200 | parse |
| 429 | sleep `Retry-After` (default exp backoff), retry ≤5 |
| 5xx / network error | exponential backoff 1, 2, 4, 8, 16s (+jitter, cap 30s), retry ≤5 |
| other 4xx | fatal → exit 1, no retry |

Timeouts: connect 5s, read 30s. Responses are Cloudflare-cached (`cf-cache-status: HIT`).

### B2. Show article, conditional GET (optional, not used)

```
GET /{locale}/articles/{id}.json
If-None-Match: W/"683348d9…"
→ 304 Not Modified | 200 { "article": {…} } + ETag
```
Scale-out path if the KB grows ×100; at 399 articles the list call is cheaper.

---

## C. Gemini API — File Search (primary provider)

Base: `https://generativelanguage.googleapis.com/v1beta` · Auth: API key (`x-goog-api-key`) · SDK: `google-genai` 3.12 (`genai.Client(api_key=…)`)
Pricing: storage free · indexing $0.15 / 1M tokens · query-time embeddings free · retrieved chunks billed as context tokens. Free tier: 1 GB of stores.

### C1. File Search stores 

```python
store = client.file_search_stores.create(config={"display_name": "kb-sync"})   # → FileSearchStore
store = client.file_search_stores.get(name="fileSearchStores/kb-sync-abc")
```
`FileSearchStore` fields used: `name`, `active_documents_count` (→ `store_total_files`), `pending_documents_count`, `failed_documents_count`.
`get` → 404 (`errors.APIError.code == 404`) is fatal (wrong `STORE_ID`): exit 1, never create silently.

### C2. Upload + long-running operation 

```python
op = client.file_search_stores.upload_to_file_search_store(
    file_search_store_name=store_name,
    file=io.BytesIO(doc.rendition.encode("utf-8")),          # from memory, not disk
    config={
        "display_name": doc.filename,                         # slug.md
        "mime_type": "text/plain",                            # Markdown is not listed as a supported type
        "custom_metadata": [
            {"key": "article_id", "string_value": "58353855836307"},
            {"key": "content_hash", "string_value": "sha256:9f2c…"},
            {"key": "source_updated_at", "string_value": "2026-12-11T18:06:45Z"},
            {"key": "slug", "string_value": "how-to-use-trash-…-58353855836307"},
            {"key": "url", "string_value": "https://support.optisigns.com/hc/en-us/articles/…"},
            {"key": "title", "string_value": "How to Use Trash to Restore Deleted Content"},
            {"key": "category", "string_value": "Create & Manage Contents"},
            {"key": "pipeline_version", "numeric_value": 1},
            {"key": "synced_at", "numeric_value": 1766200000},
        ],
        "chunking_config": {"white_space_config": {"max_tokens_per_chunk": 400, "max_overlap_tokens": 80}},
    },
)
while not op.done:                                            # backoff 1s ×1.5 → cap 10s, timeout 300s
    op = client.operations.get(op)
op.error      # → StoreError, rollback
op.response.document_name   # "fileSearchStores/…/documents/…" = our file id
```
Limits: `custom_metadata` ≤ 20 entries (we use 9) · each entry `string_value` | `numeric_value` | `string_list_value` · white-space chunking counts **words**, max 512 per chunk · max 100 MB per document.
REST equivalent: `POST /upload/v1beta/{store}:uploadToFileSearchStore` → operation; poll `GET /v1beta/{store}/upload/operations/{id}`.

### C3. Documents: list + delete 

```python
for d in client.file_search_stores.documents.list(parent=store_name, config={"page_size": 20}):  # 20 = max
    d.name, d.display_name, d.state, d.custom_metadata, d.size_bytes, d.update_time

client.file_search_stores.documents.delete(name=d.name, config={"force": True})
```
- `state`: `STATE_PENDING` → `in_progress`, `STATE_ACTIVE` → `completed`, `STATE_FAILED` → `failed`.
- `custom_metadata` is returned by `list`, which makes the store the sync-state table (no DB).
- `force: true` is **required**: without it the API answers `FAILED_PRECONDITION` for a document that has chunks. A 404 on delete counts as success (idempotent).
- ~399 documents → ~20 list pages per run.

Diff rules (implemented in `kbsync/sync.py`, provider-neutral):

| Condition | Action |
|---|---|
| article in Zendesk, no document with its `article_id` | **added** |
| document exists, `content_hash` or `pipeline_version` differs | **updated** (replace, ARCHITECTURE §7.2) |
| document exists, same hash and version, `STATE_ACTIVE` | **skipped** |
| document exists but `STATE_FAILED` / `STATE_PENDING` | **updated** (re-upload) |
| ≥2 documents share an `article_id` | keep the active one with max `synced_at`, delete the rest → `duplicates_healed` |
| document whose `article_id` is not in Zendesk | **deleted** if `PRUNE=true`, else counted as `stale` |
| document without `article_id` metadata | **unmanaged**: never touched |

### C4. `generateContent` + `file_search` (the assistant) 

```python
from google.genai import types
resp = client.models.generate_content(
    model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
    contents=question,
    config=types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,                      # OptiBot system prompt
        tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[store_name], top_k=5))],
        temperature=0.2,
    ),
)
```
**Response (fields we use)**

```jsonc
{
  "candidates": [{
    "content": { "parts": [{ "text": "- Open Files/Assets → Add App → YouTube …\nArticle URL: https://…" }] },
    "grounding_metadata": {
      "grounding_chunks": [{
        "retrieved_context": {
          "title": "how-to-use-the-youtube-app-….md",
          "text": "… <!-- Article: … | Article URL: https://… --> …",
          "document_name": "fileSearchStores/…/documents/…",
          "custom_metadata": [ { "key": "url", "string_value": "https://support.optisigns.com/hc/…" },
                               { "key": "title", "string_value": "How to Use the YouTube App" } ]
        }
      }]
    }
  }],
  "usage_metadata": { "prompt_token_count": 3120, "candidates_token_count": 180 }
}
```
Citation post-processing (`kbsync/assistant.py`): `custom_metadata.url` (fallback: `uri`, then the `Article URL:` breadcrumb in `text`) → dedupe in retrieval order → keep ≤3. If the model printed no `Article URL:` line, they are appended, so every grounded answer is cited.
Constraints: File Search cannot be combined with Google Search grounding or URL Context in the same request.

### C5. OpenAI adapter (alternative, `PROVIDER=openai`) 

Same port, same diff, same tests. Differences only:

| Step | Call |
|---|---|
| Create / validate store | `vector_stores.create(name=…, metadata=…)` / `vector_stores.retrieve(id)` |
| Upload | `files.create(file=(slug.md, bytes, "text/markdown"), purpose="assistants")` |
| Attach + state | `vector_stores.files.create(vector_store_id, file_id, attributes={…≤16 keys}, chunking_strategy={"type":"static","static":{"max_chunk_size_tokens":800,"chunk_overlap_tokens":200}})` |
| Poll | `vector_stores.files.retrieve(file_id, vector_store_id=…)` until `completed` / `failed` |
| List state | `vector_stores.files.list(vector_store_id, limit=100)` → `attributes` |
| Delete | `vector_stores.files.delete(...)` then `files.delete(file_id)` (detach does not delete the file) |
| Assistant | Responses API with `file_search` tool; `file_citation` annotations |

---

## D. GitHub Gists (public run artefact)

### D1. Update gist

```
PATCH https://api.github.com/gists/{GIST_ID}
Authorization: Bearer $GITHUB_TOKEN          # fine-grained PAT, account permission "Gists: write" only
Accept: application/vnd.github+json
X-GitHub-Api-Version: 2022-11-28
{ "files": {
    "last_run.json":  { "content": "<RunSummary JSON, pretty>" },
    "history.jsonl":  { "content": "<previous lines + new line, last 90>" }   // read via GET first (raw_url if truncated)
} }
→ 200 { "html_url": "https://gist.github.com/<user>/<id>", … }
```
A failure here never fails the job: WARN, exit code unchanged.

---

## E. Internal ports (module contracts)

The domain (cleaner, renderer, diff) is pure; every network call sits behind a small Protocol, so tests use fakes and need no network. Source: `kbsync/models.py`, `kbsync/ports.py`.

```python
@dataclass(frozen=True)
class SourceArticle:            # from scraper
    id: str; title: str; url: str; body_html: str; updated_at: str
    category: str | None = None; section: str | None = None; labels: tuple[str, ...] = ()

@dataclass(frozen=True)
class Document:                 # from cleaner + renderer
    article_id: str; slug: str; title: str; url: str; updated_at: str; category: str | None
    markdown: str               # clean file content
    rendition: str              # uploaded bytes (md + breadcrumbs)
    content_hash: str           # "sha256:" + hex(rendition)
    tokens: int                 # words (gemini) or tokens (openai)
    est_chunks: int

@dataclass(frozen=True)
class RemoteFile:               # a document in the store, state parsed from its metadata
    file_id: str; status: str   # completed | in_progress | failed | cancelled
    article_id: str | None = None; content_hash: str | None = None
    pipeline_version: int | None = None; synced_at: int | None = None; attributes: dict = {}

@dataclass
class Plan:                     # from diff, pure function
    add: list[Document]; update: list[tuple[Document, RemoteFile]]; skip: list[Document]
    delete: list[RemoteFile]; heal: list[RemoteFile]; stale: list[RemoteFile]; unmanaged: list[RemoteFile]

class ArticleSource(Protocol):
    def fetch_all(self) -> list[SourceArticle]: ...

class KnowledgeStore(Protocol):                 # GeminiStore, OpenAIStore, tests' FakeStore
    def ensure_store(self, store_id: str | None) -> str: ...
    def list_files(self) -> list[RemoteFile]: ...
    def upsert(self, doc: Document, replaces: RemoteFile | None) -> str: ...   # upload-then-delete; rollback on failure
    def remove(self, remote: RemoteFile) -> None: ...                          # idempotent
    def total_files(self) -> int: ...

class RunReporter(Protocol):
    def publish(self, summary: dict) -> str | None: ...

def clean(article: SourceArticle) -> str: ...                                   # pure, deterministic
def render(article, markdown, *, chunk_max, chunk_overlap, tokenizer) -> Document: ...
def plan(desired, actual, *, pipeline_version, prune=False) -> Plan: ...        # pure
```

---

## F. OptiBot Backend API — OpenAPI 3.1 (implemented: `kbsync/api/`)

Run `uvicorn kbsync.api.app:app` → **Swagger UI** `http://127.0.0.1:8000/docs`, ReDoc `/redoc`, schema `/openapi.json` (exported to [docs/openapi.json](openapi.json)). `/api/v1/chat/stream` is on the roadmap; everything else below is implemented.

```yaml
openapi: 3.1.0
info: { title: OptiBot Backend API, version: 1.0.0 }
servers: [ { url: http://localhost:8000 } ]
paths:
  /healthz:
    get:
      summary: Liveness + dependency check
      responses:
        "200": { description: OK, content: { application/json: { schema: { $ref: "#/components/schemas/Health" } } } }
  /api/v1/chat:
    post:
      summary: Ask OptiBot a question
      requestBody:
        required: true
        content: { application/json: { schema: { $ref: "#/components/schemas/ChatRequest" } } }
      responses:
        "200": { description: Answer, content: { application/json: { schema: { $ref: "#/components/schemas/ChatResponse" } } } }
        "400": { $ref: "#/components/responses/Error" }
        "429": { $ref: "#/components/responses/Error" }
        "502": { $ref: "#/components/responses/Error" }
  /api/v1/chat/stream:
    post:
      summary: Same as /chat, streamed as Server-Sent Events (event delta | citations | done)
      requestBody: { required: true, content: { application/json: { schema: { $ref: "#/components/schemas/ChatRequest" } } } }
      responses: { "200": { description: SSE stream, content: { text/event-stream: {} } } }
  /api/v1/messages/{message_id}/feedback:
    post:
      summary: Thumbs up/down on an answer
      parameters: [ { name: message_id, in: path, required: true, schema: { type: string } } ]
      requestBody:
        required: true
        content: { application/json: { schema: { $ref: "#/components/schemas/Feedback" } } }
      responses: { "204": { description: Stored }, "404": { $ref: "#/components/responses/Error" } }
  /api/v1/runs/latest:
    get:
      summary: Last sync RunSummary (proxied from Gist)
      responses: { "200": { description: OK, content: { application/json: { schema: { type: object } } } } }
components:
  schemas:
    ChatRequest:
      type: object
      required: [message]
      properties:
        message: { type: string, minLength: 1, maxLength: 2000 }
        conversation_id: { type: string, format: uuid }
    ChatResponse:
      type: object
      required: [conversation_id, message_id, answer, citations]
      properties:
        conversation_id: { type: string, format: uuid }
        message_id: { type: string, format: uuid }
        answer: { type: string, description: "Markdown, at most 5 bullets" }
        citations:
          type: array
          maxItems: 3
          items: { $ref: "#/components/schemas/Citation" }
        latency_ms: { type: integer }
    Citation:
      type: object
      required: [title, url]
      properties:
        article_id: { type: string }
        title: { type: string }
        url: { type: string, format: uri }
    Feedback:
      type: object
      required: [rating]
      properties:
        rating: { type: integer, enum: [-1, 1] }
        comment: { type: string, maxLength: 1000 }
    Health:
      type: object
      properties:
        status: { type: string, enum: [ok, degraded] }
        store: { type: string }
        documents: { type: integer }
    Error:
      type: object
      required: [error]
      properties:
        error: { type: object, required: [code, message],
                 properties: { code: { type: string }, message: { type: string } } }
  responses:
    Error:
      description: Error envelope
      content: { application/json: { schema: { $ref: "#/components/schemas/Error" } } }
```
Multi-turn: history is replayed from the `message` table as `contents` on each call. Rate limit: 20 req/min per IP. CORS: the widget origin only. The API key never reaches the browser.

---

## G. Cross-cutting policies

| Concern | Zendesk | Gemini | GitHub |
|---|---|---|---|
| Timeout | connect 5s / read 30s | SDK default; operation poll timeout 300s per document | 5s / 15s |
| Retries | ≤5, exp backoff + jitter, honour `Retry-After` | per-item failure → `failed`, retried by the next daily run | none (best effort) |
| Concurrency | sequential (4 calls) | 4 workers (free-tier friendly) | 1 |
| Idempotency | GET only | 404 on delete = success · diff makes reruns converge · duplicates healed | overwrite + bounded append |
| Failure impact | exit 1, nothing mutated | per-item failure → exit 2 | WARN only |

**Security:** secrets only from env; `Config.__repr__` excludes keys; no secret ever lands in logs, Gist, or the image (`.dockerignore` excludes `.env`) · minimal-scope tokens (GitHub PAT limited to Gists) · the job never deletes documents that lack its `article_id` metadata.

**Testing map** (74 tests, `pytest`, no network)

| Layer | Test file | What |
|---|---|---|
| `clean` | `test_cleaner.py` | every rule in ARCHITECTURE §6 on snippets mirroring live HTML |
| `render` | `test_renderer.py` | slug, breadcrumbs outside code fences, hash, chunk estimate |
| `plan` | `test_sync.py` | all diff rules incl. duplicates, prune, unmanaged |
| `ZendeskSource` | `test_scraper.py` | cursor pages, sideloads, drafts, `Accept` header, 429/5xx/404 |
| `GeminiStore` | `test_gemini_store.py` | metadata + chunking sent, force delete, replace order, rollback, state mapping |
| `OpenAIStore` | `test_openai_store.py` | replace order, rollback, attribute parsing |
| `assistant` | `test_assistant.py` | verbatim prompt, ≤3 unique citations, breadcrumb fallback, URL append |
| `pipeline` | `test_pipeline.py` | run twice → `skipped=N`; update; failure → exit 2; dry run; <30 → exit 1; prune |
| `config` | `test_config.py` | provider defaults, key aliases, limits |
