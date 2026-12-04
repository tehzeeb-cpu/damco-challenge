# RecallGrid — Architecture, Tradeoffs & Failure Modes

> **Track A (Engineers) — Build At Damco**  
> System design document covering component boundaries, engineering tradeoffs, failure modes, and honest limitations.

---

## 1. High-Level Architecture

```mermaid
flowchart LR
    UI["React + Vite Console\n(SSE Live Telemetry)"] -->|/api/*| API["FastAPI REST + SSE Router"]
    API -->|Enqueue URL / PDF / Note| Q["SQLite WAL Job Queue\n(locked_until Lease)"]
    Q -->|Claim Job| W["Asyncio Worker Pool\n(Concurrency = 3)"]
    W --> CB["Per-Domain Circuit Breaker\n(CLOSED / OPEN / HALF_OPEN)"]
    CB --> RL["Per-Domain Token Bucket\nRate Limiter"]
    RL --> F["Resilient HTTP Fetcher\n(SSRF Guard + Fault Rules)"]
    F --> EXT["Extractors\n(HTML / PDF / Markdown)"]
    EXT -->|SHA-256 + Canonical URL| DEDUP["Deduplication Gate"]
    DEDUP --> DB[("SQLite WAL\ndocuments + FTS5 + TF Vectors")]
    API -->|/api/search| SEARCH["Hybrid Search Engine\n(BM25 + TF-IDF -> RRF k=60)"]
    DB --> SEARCH
    SEARCH --> SYN["Cited Answer Synthesizer\n(Extractive + Optional LLM)"]
```

---

## 2. Ingestion Job State Machine

```mermaid
stateDiagram-v2
    [*] --> PENDING: Enqueue URL / PDF / Note
    [*] --> DEDUPED: Canonical URL already indexed
    PENDING --> FETCHING: Worker acquires lease (URL)
    PENDING --> EXTRACTING: Worker acquires lease (PDF / Note)
    FETCHING --> EXTRACTING: HTTP 200 OK
    FETCHING --> RETRY_SCHEDULED: 429 / 5xx / Timeout / Rate Limit / Open Breaker
    FETCHING --> DEAD_LETTER: 404 / 403 / SSRF / Max Retries Exhausted
    RETRY_SCHEDULED --> FETCHING: next_run_at <= now
    EXTRACTING --> INDEXING: Text & metadata extracted
    EXTRACTING --> DEAD_LETTER: Empty / Scanned PDF / Corrupt Body
    INDEXING --> READY: Stored in documents + FTS5
    INDEXING --> DEDUPED: SHA-256 content_hash match
    DEAD_LETTER --> PENDING: Operator Replay (/retry or /retry-dlq)
```

---

## 3. Key Engineering Tradeoffs ("Why X Instead of Y?")

| Decision | Chosen (`X`) | Alternative (`Y`) | Why `X` Fits Today | What Would Make Me Switch to `Y` |
| :--- | :--- | :--- | :--- | :--- |
| **Storage & Search** | **SQLite WAL + FTS5 + JSON TF Vectors** | PostgreSQL + Redis + Qdrant/Pinecone | Zero external infrastructure; single-file portable backup; sub-10ms hybrid search up to ~50k docs; `BEGIN IMMEDIATE` atomic lease claiming. | Multi-node horizontal write scaling, >100k documents, or multi-tenant team SaaS -> migrate queue to Redis/Postgres `SKIP LOCKED` and vectors to `pgvector`. |
| **Job Queue** | **DB-persisted lease queue (`locked_until`)** | In-memory `asyncio.Queue` or Celery + RabbitMQ | In-memory queues lose all tabs on process restart; Celery requires running a separate broker + worker daemon. Lease timestamps recover crashed jobs automatically. | High-throughput distributed scraping across multiple machines -> RabbitMQ/SQS + dedicated worker pods. |
| **Semantic Layer** | **Zero-dependency sublinear TF-IDF + RRF (`k=60`)** | Local PyTorch SentenceTransformers or mandatory OpenAI embeddings | Avoids 2GB+ ML wheel installs, GPU dependency, and API key barriers for reviewers; pairs with FTS5 BM25 so exact error codes (`HTTP_429`) and conceptual terms both rank accurately. | Users querying pure synonyms with zero lexical overlap (e.g., `"car"` vs `"automobile"`) -> swap `compute_tf_vector()` behind an `Embedder` interface for `bge-small-en` or `text-embedding-3-small`. |
| **Q&A Synthesis** | **Deterministic extractive cited synthesis + optional LLM** | Mandatory LLM RAG call | Never fails or hallucinates when offline or without an API key; guarantees every claim links to `[1]`, `[2]` vault sources. | Users wanting multi-document abstractive reasoning -> set `RECALLGRID_LLM_API_KEY`. |
| **Real-Time UI** | **Server-Sent Events (`GET /api/events`)** | Polling every 1s or bidirectional WebSockets | Unidirectional server-to-client telemetry needs zero client-to-server socket framing, reconnects natively in browsers, and avoids noisy polling traffic. | Collaborative multi-user editing -> WebSockets. |

---

## 4. Failure Modes & System Behavior

1. **Upstream Domain Rate-Limiting (`HTTP 429`) or Slowdown (`TIMEOUT`)**:
   - Token Bucket prevents bursting more than `rate_limit_capacity` requests per domain.
   - If a 429/timeout still occurs, the job moves to `RETRY_SCHEDULED` with exponential backoff + jitter (`1.5s * 2^(attempt-1) + jitter`) and increments domain failure count.
   - After 3 consecutive failures, the domain's Circuit Breaker opens (`OPEN` for 15s), deferring queued jobs for that domain *without* burning their `attempt_count`.
2. **Permanent Link Rot (`HTTP 404` / `410`) or SSRF Attempts (`127.0.0.1`)**:
   - Classified as `retryable=False`. Routed directly to `DEAD_LETTER` on attempt 1 so worker slots are never wasted retrying dead URLs.
3. **Worker Crash Mid-Job**:
   - Every claimed job holds a 30s `locked_until` lease. Upon restart, any job stuck in `FETCHING` / `EXTRACTING` / `INDEXING` with `locked_until < now` is automatically reclaimed.
4. **FTS5 Query Syntax Crashes**:
   - User queries containing stack traces or symbols like `HTTP_429: /api/v1?a=b (fail)` would crash raw SQLite `MATCH`. `_safe_fts_query()` tokenizes and quotes terms safely before matching.
5. **Duplicate Bookmarks & Mirrors**:
   - Canonicalization strips `utm_*`, `fbclid`, `gclid`, fragments, and trailing slashes; `SHA-256` content hashing catches identical articles hosted on different mirror domains.

---

## 5. Self-Awareness: What's Broken / Known Limitations

Being transparent about what this v1 does **not** solve yet:

- **JavaScript-Rendered SPAs**: `httpx` + `BeautifulSoup` fetches static HTML. Sites that render content purely client-side (e.g., Twitter/X or heavy React SPAs without SSR) yield minimal text. *Fix:* Add an optional Playwright headless fallback only when extracted text length < threshold.
- **Scanned Image PDFs (No OCR)**: `pypdf` extracts embedded text layers; scanned PDFs raise `EXTRACTION_ERROR` and route cleanly to `DEAD_LETTER`. *Fix:* Plug in Tesseract/PaddleOCR worker stage.
- **Vocabulary-Mismatch Synonyms**: Pure TF-IDF won't match `"latency spike"` to `"slow tail response"` unless dense embeddings are enabled. *Fix:* Add optional ONNX `all-MiniLM-L6-v2` local embedder.
- **Single-Process SQLite Write Lock**: WAL handles concurrent reads well, but high write concurrency (>50 workers) will hit SQLite single-writer contention.
