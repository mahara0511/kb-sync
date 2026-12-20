# OptiBot — Architecture

> OptiBot keeps the OptiSigns help center mirrored in a **Gemini File Search store** (daily, delta only) and answers support questions with cited article URLs through a backend REST API.
> Interface contracts: [API_SPEC.md](API_SPEC.md). The core is provider-neutral; an OpenAI Vector Store adapter implements the same port (`PROVIDER=openai`).

---

## 1. Goals, non-goals, constraints

| | |
|---|---|
| **Goals** | Mirror every published article as clean Markdown · programmatic upload to a file search store · daily re-sync uploading **only the delta** · answers cite `Article URL:` · `docker run … main.py` runs once, exits 0 |
| **Non-goals** | Multi-tenant SaaS, real-time sync (webhooks), multi-language KB, custom embedding infra |
| **Constraints** | No hard-coded keys · container is **ephemeral** (no local disk survives between runs) · low running cost |
| **Quality attributes** | Idempotent (re-running never duplicates) · self-healing after a crash mid-run · observable (counts per run, public run artefact) · deterministic output (same HTML → same bytes → same hash) |

### Source and platform characteristics

| Fact | Consequence for the design |
|---|---|
| `GET /api/v2/help_center/en-us/articles.json` is **public** (no auth), 399 articles; answers **415** without `Accept: application/json` | No Zendesk credentials; client always sends `Accept` |
| `/api/v2/help_center/incremental/articles.json` → **401** | Cannot ask Zendesk "what changed since T"; must re-list everything and **diff by content hash** |
| Cursor pagination `page[size]=100` works (`meta.has_more`, `links.next`); `include=sections,categories` sideload works | 4 requests list the whole KB with breadcrumbs |
| Bodies: 464 one-column `<table>` callouts (NOTE 242, IMPORTANT 80, TIP 34…), 48 real data tables, `<a name>` anchors, iframes (Canva 23, YouTube 19, Wistia 1), `<pre><code class="language-auto">`, a stray `<your name="name">`, relative image `src` | Cleaner needs explicit rules (see §6) |
| Gemini File Search: storage free, indexing $0.15 / 1M tokens, query-time embeddings free; Free tier store limit 1 GB | Whole corpus ≈ $0.06 one-time; daily deltas ≈ $0 |
| Gemini documents carry `custom_metadata` (≤20 entries) and `documents.list` returns it | Sync state can live in the store itself (ADR-4) |
| Gemini white-space chunking counts **words**, max 512 per chunk; deleting a document with chunks needs `force=true` | Chunk config in words (ADR-7); delete always forced |
| No documented way to attach an API-created File Search store in the AI Studio UI | Assistant is served through our own backend API (ADR-3) |

---

## 2. C1 — System Context

![C1 — System Context diagram of OptiBot](diagrams/c1-system-context.svg)

PNG: [c1-system-context.png](diagrams/c1-system-context.png)

---

## 3. C2 — Containers

![C2 — Container diagram of OptiBot](diagrams/c2-containers.svg)

PNG: [c2-containers.png](diagrams/c2-containers.png)

### Container responsibilities

| Container | Tech | Responsibility | State |
|---|---|---|---|
| **Sync Job** | Python 3.12, `requests`, `beautifulsoup4`, `markdownify`, `google-genai` | One idempotent pass: fetch → normalize → hash → diff → apply delta → report | **Stateless** (reads state from the store) |
| **Markdown corpus** | Files on disk | Human-inspectable output of the cleaner; uploaded renditions derive from it | Rebuilt every run |
| **File Search store** | Gemini managed | Chunking, embedding, retrieval · **doubles as the sync-state store** via per-document `custom_metadata` | Durable |
| **Run artefact** | `last_run.json` on the VM, published to a public GitHub Gist (`last_run.json` + `history.jsonl`) | Linkable evidence of each run: added / updated / skipped counts and per-item list | 90 days (Gist: durable) |
| **OptiBot Backend** | FastAPI, `kbsync/api/` + `kbsync/assistant.py` | `POST /api/v1/chat` (multi-turn) with the verbatim system prompt, `file_search` tool and ≤3 citations from grounding metadata; feedback, `/healthz`, `/api/v1/runs/latest`; Swagger UI at `/docs` | Stateless process |
| **Chat DB** | SQLite (`chat.db`) | Conversations, messages, citations, feedback (§5.3) | Durable |
| Chat Widget *(planned)* | Embeddable HTML/JS | OptiBot-style UI on top of the backend | — |

### Inside the Sync Job (module view — one level below C2, for orientation)

```
main.py ─► config ─► scraper ─► cleaner ─► renderer ─► sync (diff) ─► gemini_store ─► reporter
             │          │           │           │             │               │             │
           env vars   Zendesk    HTML→MD    rendition     desired vs     KnowledgeStore   stdout +
           validated  client     rules §6   hash, chunks  actual state   port (or openai)  last_run.json
```

---

## 4. Key decisions (ADR summary)

| # | Decision | Alternatives | Why |
|---|---|---|---|
| ADR-1 | **Zendesk API**, not HTML crawling | Scrapy/Playwright on HTML pages | Clean body only (no nav/ads by construction), stable IDs, `updated_at`, 4 requests total |
| ADR-2 | **Gemini File Search** behind a provider port | OpenAI Vector Store (kept as adapter), self-hosted pgvector | Free storage + free tier, ~$0.06 to index the corpus; citations via grounding metadata; zero infra. The port keeps OpenAI one env var away |
| ADR-3 | **Assistant served through our own API** (`generateContent` + `file_search`) in a FastAPI backend | AI Studio UI | AI Studio has no documented way to use an API-created File Search store; owning the API gives multi-turn history, feedback, rate limiting and a stable contract |
| ADR-4 | **Sync state stored in document `custom_metadata`** (`article_id`, `content_hash`, …) | SQLite on a volume, S3 manifest, Postgres | Container is ephemeral; state lives next to the data it describes → cannot drift; no extra infra |
| ADR-5 | **Diff by SHA-256 of the upload rendition**, `updated_at` only logged | `updated_at` / ETag only | `updated_at` changes on no-op edits; hash also catches *our* cleaner changes. `pipeline_version` forces full resync on demand |
| ADR-6 | **One document per article** + URL breadcrumb injected at each H2 in the upload rendition | One document per section | Citations map 1:1 to articles; most chunks still carry an `Article URL:` line |
| ADR-7 | **White-space chunking 400 words / 80 overlap** | 256/40, 512/80 (at the cap) | Measured: H2 section median 97 words, p90 416 → a chunk ≈ one section; 20% overlap keeps step continuity; stays below the 512 cap. Corpus estimate: 256/40 → 1,813 chunks · 400/80 → 1,238 · 512/80 → 976 |
| ADR-8 | **Replace = upload-new-then-delete-old** | delete-then-upload | No window where an article is missing from retrieval; crash leaves a duplicate that the next run heals |
| ADR-9 | **System cron on an Ubuntu VM** running the Docker image (`deploy/run.sh`), run report published to a public Gist | GitHub Actions `schedule`, DigitalOcean / Railway cron | Exact start time (Actions schedules can start late or be skipped), no paid platform, same image as local and CI. Each run pulls `main` and rebuilds, so deploys are a `git push`. Trade-off: one VM to keep alive, and logs are private, hence the Gist |

---

## 5. Data design ("DB design")

There is deliberately **no database** in the core job (ADR-4). State is split across systems that already exist; this section defines the logical model and maps each entity to its physical home.

### 5.1 Logical ERD

```mermaid
erDiagram
    ZD_CATEGORY ||--o{ ZD_SECTION : contains
    ZD_SECTION ||--o{ ZD_ARTICLE : contains
    ZD_ARTICLE ||--|| ARTICLE_DOCUMENT : "normalized into"
    ARTICLE_DOCUMENT ||--o| STORE_DOCUMENT : "uploaded as (current)"
    FILE_SEARCH_STORE ||--o{ STORE_DOCUMENT : holds
    STORE_DOCUMENT ||--o{ CHUNK : "split into (managed)"
    SYNC_RUN ||--o{ SYNC_RUN_ITEM : records
    ZD_ARTICLE ||--o{ SYNC_RUN_ITEM : "affected by"

    ZD_CATEGORY {
        bigint id PK
        string name
    }
    ZD_SECTION {
        bigint id PK
        bigint category_id FK
        string name
    }
    ZD_ARTICLE {
        bigint id PK "Zendesk article id"
        bigint section_id FK
        string title
        string html_url "becomes Article URL"
        text body "HTML"
        bool draft
        datetime updated_at
        string[] label_names
    }
    ARTICLE_DOCUMENT {
        bigint article_id PK
        string slug UK "title-kebab + id"
        string path "articles/slug.md"
        text markdown "clean, human-readable"
        text rendition "md + breadcrumbs, what is uploaded"
        string content_hash "sha256(rendition)"
        int words
        int est_chunks
    }
    FILE_SEARCH_STORE {
        string name PK "fileSearchStores/..."
        string display_name "kb-sync"
        int active_documents_count
        string embedding_model
    }
    STORE_DOCUMENT {
        string name PK "fileSearchStores/.../documents/..."
        string display_name "slug.md"
        string state "STATE_PENDING|ACTIVE|FAILED"
        string meta_article_id "STATE KEY"
        string meta_content_hash "STATE"
        string meta_source_updated_at
        string meta_slug
        string meta_url
        string meta_title
        string meta_category
        number meta_pipeline_version
        number meta_synced_at "epoch"
        int size_bytes
    }
    CHUNK {
        string id "managed by Gemini, not exposed"
        text text
        vector embedding
    }
    SYNC_RUN {
        string run_id PK "uuid"
        datetime started_at
        datetime finished_at
        string status "success|partial|failed"
        int added
        int updated
        int skipped
        int deleted
        int failed
        int files_embedded
        int est_chunks
    }
    SYNC_RUN_ITEM {
        string run_id FK
        bigint article_id FK
        string action "added|updated|skipped|deleted|healed|failed"
        string old_document
        string new_document
        string reason
    }
```

### 5.2 Physical mapping

| Entity | Lives in | Written by | Read by | Retention |
|---|---|---|---|---|
| ZD_* | Zendesk | OptiSigns staff | Sync Job | Source of truth |
| ARTICLE_DOCUMENT | `articles/<slug>.md`: rebuilt each run into `~/kb-sync/logs/articles/` on the VM (a snapshot is committed to the repo) | cleaner | uploader, maintainers | Rebuilt each run |
| FILE_SEARCH_STORE / CHUNK | Gemini | uploader / Gemini | file_search | Until deleted |
| **STORE_DOCUMENT custom_metadata** | Gemini document `custom_metadata` (≤20 entries) | uploader | diff engine | **= the state table** |
| SYNC_RUN (+ items) | VM: `~/kb-sync/logs/sync.log` + `last_run.json`; public Gist: `last_run.json` + `history.jsonl` | pipeline / reporter | maintainers, backend, reviewers | Gist keeps the last 90 runs |

**custom_metadata schema on each document** (limit: 20 entries; each is `string_value` or `numeric_value`):

| Key | Type | Example | Purpose |
|---|---|---|---|
| `article_id` | string | `"58353855836307"` | Join key to Zendesk (string: exceeds JS-safe int) |
| `content_hash` | string | `"sha256:9f2c…"` | Delta detection |
| `source_updated_at` | string | `"2026-12-11T18:06:45Z"` | Logging / debugging |
| `slug` | string | `"how-to-use-trash-…-58353855836307"` | Human readability |
| `url` | string | `"https://support.optisigns.com/hc/en-us/articles/…"` | **Citation URL** returned in grounding metadata |
| `title` | string | `"How to Use Trash to Restore Deleted Content"` | Citation title |
| `category` | string | `"Create & Manage Contents"` | Optional `metadata_filter` in file_search |
| `pipeline_version` | number | `1` | Bump to force a full re-upload |
| `synced_at` | number | `1766200000` | Duplicate resolution (keep newest) |

**Invariants**
1. At most one `STATE_ACTIVE` document per `article_id` after a successful run (duplicates are healed: keep max `synced_at`, delete rest).
2. `meta_content_hash == ARTICLE_DOCUMENT.content_hash` for every skipped article.
3. A document whose upload failed is deleted in the same run (rollback); documents without `article_id` metadata are never touched (they were not created by the job).

### 5.3 Backend chat schema (SQLite, `kbsync/api/db.py`)

Used by the backend only; the sync job stays database-free. Portable to Postgres unchanged.

```sql
CREATE TABLE conversation (
  id          TEXT PRIMARY KEY,                 -- uuid
  created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE message (
  id              TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversation(id) ON DELETE CASCADE,
  role            TEXT NOT NULL CHECK (role IN ('user','model')),
  content         TEXT NOT NULL,                -- replayed as model history on the next turn (last 10)
  latency_ms      INTEGER,
  created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  seq             INTEGER NOT NULL              -- order within the conversation
);
CREATE INDEX ix_message_conv ON message(conversation_id, seq);

CREATE TABLE message_citation (
  message_id  TEXT NOT NULL REFERENCES message(id) ON DELETE CASCADE,
  position    INTEGER NOT NULL,                 -- 1..3
  title       TEXT NOT NULL,
  url         TEXT NOT NULL,
  PRIMARY KEY (message_id, position)
);

CREATE TABLE feedback (
  message_id  TEXT PRIMARY KEY REFERENCES message(id) ON DELETE CASCADE,
  rating      SMALLINT NOT NULL CHECK (rating IN (-1, 1)),
  comment     TEXT,
  created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

---

## 6. Normalization pipeline (cleaner spec)

Order matters; each rule has a unit test (`tests/test_cleaner.py`).

| # | Input pattern (seen in live data) | Output |
|---|---|---|
| 1 | `<script>`, `<style>`, `<noscript>`, nav chrome, HTML comments | removed |
| 2 | Unknown pseudo-tags like `<your name="name"></your>` | literal text `[your name]`, so the sentence keeps its meaning |
| 3 | Empty anchors `<a name="X"></a>`, `<p>` containing only them | removed; heading `id`s dropped |
| 4 | 1-column `<table>`; first cell ≤40 chars (NOTE / TIP / IMPORTANT / Use Case …) | `> **NOTE**` blockquote callout; long first cell → plain blockquote |
| 5 | Real multi-column tables | GFM pipe table (first row = header if no `<th>`); cells single-line (`<br>`), `\|` escaped |
| 6 | `<figure><img src alt></figure>` | `![alt](src)` (alt text is valuable for retrieval) |
| 7 | `<iframe>` YouTube / youtube-nocookie | `[▶ YouTube video](https://www.youtube.com/watch?v=ID)` |
| 8 | `<iframe>` Canva / Wistia / other, `<video>` | `[▶ Canva design](…)`, `[▶ Wistia video](…)`, `[▶ Video](…)` |
| 9 | `<pre><code class="language-X">` | fenced block, language `X` unless `auto` |
| 10 | Links: relative (`/hc/...`, `/attachments/...`), in-page (`#Anchor`), absolute, `mailto:` | preserved verbatim; never autolinked |
| 11 | `<span style=…>`, `wysiwyg-*` classes, `<colgroup>`, `<br>` at the end of a link | unwrapped / dropped |
| 12 | `&nbsp;`, zero-width chars, empty bold, stray hard breaks, 3+ blank lines; `<your tenant>` text outside code | normalized; `<` escaped outside code so renderers do not swallow it |
| 13 | Headings | ATX `#`, plain text; images moved out of headings; document starts with `# {title}` |

**Document header** (clean file):

```markdown
# How to Use Trash to Restore Deleted Content

Article URL: https://support.optisigns.com/hc/en-us/articles/58353855836307-How-to-Use-Trash-to-Restore-Deleted-Content
Category: Create & Manage Contents › Assets
Last updated: 2026-12-11

---
```

**Upload rendition** = clean file + after every `## ` heading (outside code fences) one line
`<!-- Article: {title} | Article URL: {url} -->` → chunks taken from the middle of long articles still carry the citation target. The `.md` files people read stay clean.

---

## 7. Main flows (sequence diagrams)

### 7.1 Daily sync run (happy path, delta only)

```mermaid
sequenceDiagram
    autonumber
    participant Cron as VM cron (deploy/run.sh)
    participant Job as Sync Job (main.py)
    participant ZD as Zendesk API
    participant FS as Gemini File Search
    participant OP as Gemini Operations
    participant G as GitHub Gist (public)

    Cron->>Cron: 10:10 UTC: flock, git pull, docker build (cached)
    Cron->>Job: docker run --env-file .env kb-sync main.py
    Job->>Job: validate config, run_id = uuid4
    loop until meta.has_more == false (≈4 pages)
        Job->>ZD: GET /help_center/en-us/articles.json?page[size]=100&include=sections,categories
        ZD-->>Job: 200 articles[], sections[], categories[], links.next
    end
    Job->>Job: drop drafts, clean HTML to Markdown, write articles/slug.md
    Job->>Job: build rendition, sha256 hash, word count, est chunks
    Job->>FS: GET fileSearchStores/{id} (validate)
    loop pageSize 20 (≈20 pages)
        Job->>FS: GET .../documents?pageSize=20&pageToken=…
        FS-->>Job: documents[] with custom_metadata {article_id, content_hash, synced_at}
    end
    Job->>Job: diff desired vs actual → added, updated, skipped, deleted, duplicates
    par bounded concurrency (4 workers)
        Job->>FS: uploadToFileSearchStore (rendition, display_name, custom_metadata, chunking_config)
        FS-->>Job: operation
        loop until operation.done
            Job->>OP: operations.get(operation)
        end
        Job->>FS: DELETE superseded document (force=true)
    end
    Job->>FS: DELETE duplicates and removed articles (force=true)
    Job->>Job: log summary line
    Job->>Job: write last_run.json (mounted /out volume)
    Job->>G: PATCH /gists/{id} last_run.json + history.jsonl
    Job-->>Cron: exit 0 (appended to logs/sync.log)
```

### 7.2 Updating one article safely (crash-tolerant replace)

```mermaid
sequenceDiagram
    autonumber
    participant Job as Sync Job
    participant FS as File Search store
    participant OP as Operations

    Note over Job: article 123 hash changed (old document doc-A)
    Job->>FS: uploadToFileSearchStore {article_id 123, content_hash new, synced_at now}
    FS-->>Job: operation op-1
    loop poll with backoff (1s to 10s, max 5 min)
        Job->>OP: operations.get(op-1)
        OP-->>Job: done?, error?, response.document_name
    end
    alt done without error
        Job->>FS: DELETE doc-A (force=true)
        Note over Job: action = updated
    else error or timeout
        Job->>FS: DELETE new document if one was created
        Note over Job: keep doc-A live, action = failed, retried next run, exit code 2
    end
    Note over Job,FS: If the process dies between upload and delete, two documents share article_id.<br/>Next run keeps the newest synced_at and deletes the other (self-healing).
```

### 7.3 First run (bootstrap)

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Maintainer
    participant Job as Sync Job
    participant FS as File Search store
    participant B as OptiBot Backend

    Dev->>Job: docker run --env-file .env image (no STORE_ID)
    Job->>FS: fileSearchStores.create {display_name kb-sync}
    FS-->>Job: fileSearchStores/kb-sync-abc
    Job->>Job: every article is added (no existing state)
    Job->>FS: upload all documents (same path as 7.1)
    Job-->>Dev: log "Created File Search store ... set STORE_ID=..." + SUMMARY
    Dev->>Dev: save STORE_ID in .env (local and on the VM)
    Dev->>B: POST /api/v1/chat {"message": "How do I add a YouTube video?"}
    B-->>Dev: answer + citations with Article URL lines (smoke test)
```

### 7.4 Answering a question with citations

```mermaid
sequenceDiagram
    autonumber
    actor U as End-user
    participant C as OptiBot Backend
    participant M as Gemini generateContent
    participant FS as File Search store

    U->>C: "How do I add a YouTube video?"
    C->>M: generateContent {system_instruction verbatim, tools file_search(store, top_k 5), temperature 0.2}
    M->>FS: retrieve relevant chunks (query embedding, free)
    FS-->>M: chunks with text (incl. Article URL breadcrumbs) + custom_metadata
    M-->>C: text (≤5 bullets) + grounding_metadata.grounding_chunks[].retrieved_context
    C->>C: citations = unique custom_metadata.url (fallback: breadcrumb in chunk text), max 3
    C->>C: if the text has no "Article URL:" line, append them
    C-->>U: answer + Sources list
```

### 7.5 Store-document lifecycle (per article)

```mermaid
stateDiagram-v2
    [*] --> Uploading: uploadToFileSearchStore
    Uploading --> Pending: operation running (STATE_PENDING)
    Pending --> Active: operation done (STATE_ACTIVE)
    Pending --> Failed: operation error or timeout
    Failed --> [*]: deleted (force), retried next run
    Active --> Superseded: newer version Active
    Active --> Removed: article gone from Zendesk (PRUNE=true)
    Superseded --> [*]: deleted (force)
    Removed --> [*]: deleted (force)
```

---

## 8. Deployment view

```mermaid
flowchart LR
    dev["Developer laptop"] -- "git push" --> repo["GitHub repo"]
    repo -- "Actions: ruff, pytest, docker build" --> ci["CI"]
    repo -- "git pull on each run" --> vm["Ubuntu 24.04 VM (ARM64)<br/>cron 10 10 * * * UTC → deploy/run.sh<br/>docker build → docker run main.py"]
    vm -- "--env-file" --- sec[".env (chmod 600)<br/>GEMINI_API_KEY, STORE_ID,<br/>GIST_ID, GITHUB_TOKEN"]
    vm -- "stdout" --> logs["logs/sync.log<br/>logs/last_run.json"]
    vm -- "PATCH" --> gist["Public Gist<br/>last_run.json + history.jsonl"]
    vm --> zd["Zendesk"] & gem["Gemini API"]
```

| Concern | Choice |
|---|---|
| Image | `python:3.12-slim`, non-root user, `PYTHONUNBUFFERED=1`, deps pinned in `requirements.txt` |
| Entrypoint | `ENTRYPOINT ["python"]`, `CMD ["main.py"]` → `docker run -e API_KEY=… image main.py` runs one sync and exits |
| Scheduler | System cron on the VM (UTC): `10 10 * * * KB_TRIGGER=cron ~/kb-sync/deploy/run.sh` (see `deploy/crontab`). Each log block records `trigger=cron` or `trigger=manual` |
| Concurrency | `flock` in `deploy/run.sh` keeps one run at a time; the job is idempotent, so a manual run next to the scheduled one is harmless (the diff converges) |
| Updates | `deploy/run.sh` runs `git pull --ff-only` and a cached `docker build` before each sync, so the VM always runs `main`; if that fails it runs the existing image |
| Secrets | `~/kb-sync/.env` on the VM (mode 600, passed with `--env-file`, never baked into the image); GitHub token limited to the `gist` scope; `.env.sample` in repo, `.env` git-ignored |
| Cost | Existing VM, no extra charge; Gemini storage free, indexing ≈ $0.06 for the full corpus, deltas ≈ $0; job runtime ~20–40 s/day |
| Manual runs | `.github/workflows/daily-sync.yml` (*Manual sync*) runs the same image on a GitHub runner on demand, with public logs |

---

## 9. Observability

**Log format** (human-readable, one summary line machine-parsable; timestamps UTC):

```
2026-12-21T10:00:02Z INFO  run=4f1c… starting (dry_run=False)
2026-12-21T10:00:05Z INFO  fetched articles=399 drafts_skipped=0 pages=4
2026-12-21T10:00:12Z INFO  cleaned docs=399 words=373265 est_chunks=1271 -> articles/
2026-12-21T10:00:15Z INFO  diff add=2 update=1 skip=396 delete=0 heal=0 stale=0 unmanaged=0
2026-12-21T10:00:31Z INFO  added   how-to-…-58353855836307
2026-12-21T10:00:32Z INFO  SUMMARY {"run_id":"4f1c…","status":"success","provider":"gemini","counts":{"added":2,"updated":1,"skipped":396,…},"embedding":{"files_embedded":3,"est_chunks_embedded":9,"store_total_files":399,…},"duration_s":30.2}
```

`last_run.json` = the SUMMARY object + per-item list (`article_id`, `action`, `slug`, `old_file_id`, `new_file_id`, `reason`).

**Where to look after a scheduled run:**

| Signal | Location |
|---|---|
| Public run report (counts, embedding, status) | [Gist](https://gist.github.com/mahara0511/6e6f36ea34a10e9ec6e044e4332c580e): `last_run.json` (latest) and `history.jsonl` (last 90 runs) |
| Full log stream (fetch, diff, each upload, `SUMMARY` line) | VM: `~/kb-sync/logs/sync.log`, one block per run with `trigger=cron` |
| Proof that cron started it | VM: `journalctl -u cron` shows the `CMD (KB_TRIGGER=cron …)` line at 10:10 UTC |
| Failure signal | `exit=1` / `exit=2` in `sync.log` and `"status"` in the Gist |
| Latest run, from the backend | `GET /api/v1/runs/latest` (reads `last_run.json`) |

**Exit codes:** `0` success (including "nothing changed") · `1` fatal (config/auth/Zendesk unreachable/<30 articles; nothing mutated) · `2` partial (some items failed; others applied).

---

## 10. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Chunk lacks `Article URL:` → uncited answer | Breadcrumb comment per H2 in rendition (ADR-6); citations also come from `custom_metadata.url`; `finalize()` appends URLs if the model omits them |
| AI Studio cannot show the store | Assistant served through our backend API (ADR-3) |
| Markdown MIME not documented for File Search | Upload as `text/plain` (whitespace chunking is MIME-independent) |
| Cleaner change reformats every doc → full re-upload | Expected and correct (hash of rendition); `DRY_RUN=true` previews delta first |
| Gemini 429 / 5xx, free-tier rate limits | Bounded concurrency (4), polling backoff, per-item failure → exit 2 and retry next run |
| Crash mid-run | Upload-then-delete + duplicate healing (ADR-8) + rollback of failed uploads |
| Key leakage | No keys in code/logs; `Config.__repr__` excludes secrets; `.env` on the VM is mode 600; GitHub token has only the `gist` scope |
| VM down or reboots | Cron resumes on boot; a missed day is caught up by the next run (the diff converges); *Manual sync* on GitHub runs the same job if needed |
| Bad commit on `main` breaks the build | `deploy/run.sh` falls back to the existing image; CI blocks broken builds before merge |
