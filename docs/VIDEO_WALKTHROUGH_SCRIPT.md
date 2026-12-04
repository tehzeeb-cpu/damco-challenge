# Damco Builder Challenge (Track A: Engineers) — Video & Live Interview Guide

## Video Recording Plan (Target: 7–8 minutes, max 10 min)

> Damco's rubric checks: **Problem Identification**, **Technical Understanding**, **Scoping**, and **Self-Awareness**.  
> Remember: *"Clear thinking matters more than perfect diagrams."*

---

### Segment 1: Problem Framing (1.5 – 2 min)
- **Hook**: "Every week while debugging or researching architecture, I end up with 60+ open browser tabs, saved PDFs, and random notes. Bookmarks don't work because links rot (404), tracking URLs create duplicates, and you can't search *inside* the content of saved tabs when you remember a concept or error code three weeks later."
- **Why a simple script fails**: "A 30-line Python scraper breaks immediately in the real world: one rate-limited domain (`429`) or hanging socket stalls all other URLs, crashing mid-run loses your queue, and `LIKE '%query%'` search misses ranking and relevance."
- **Scope**: "I built **RecallGrid**, a local-first asynchronous knowledge ingestion & hybrid search system."

---

### Segment 2: System Design + Live Demo (3 – 3.5 min)
Walk through the UI and architecture side-by-side:
1. **Capture & Deduplication**:
   - Open **Capture** tab -> click **Insert Sample Tabs** (shows two URLs differing only by `?utm_source=hn` and `#coroutines`) -> click **Queue URLs**, or click **Load Offline Engineering Vault**.
   - Show **Pipeline & Health**: point out how URL canonicalization immediately marks the second URL `DEDUPED` without making a redundant HTTP request.
2. **Async Queue + Resilience**:
   - Explain SQLite WAL + `BEGIN IMMEDIATE` lease claiming (`locked_until`), per-domain Token Bucket rate limiter, and `CLOSED -> OPEN -> HALF_OPEN` Circuit Breaker.
3. **Failure Simulator Live Edge Case (Required!)**:
   - Open **Failure Simulator** tab -> select `HTTP_429` or `HTTP_500` for `httpbin.org` -> click **Inject & Queue Probe URL**.
   - Switch to **Pipeline & Health**: show live SSE updates as it transitions `RETRY_SCHEDULED` (exponential backoff + jitter), trips the Circuit Breaker to `OPEN`, or routes permanent `HTTP_404` straight to `DEAD_LETTER` on attempt 1.
   - Clear the fault rule and click **Replay All DLQ** -> watch it recover to `READY`.
4. **Hybrid Search (BM25 + Semantic RRF)**:
   - Open **Search & Vault** -> query `"HTTP_429 backoff"` or `"PgBouncer pooling"`.
   - Point out the `RRF`, `BM25 #rank`, `Sem #rank` badges and the `[1]`, `[2]` cited synthesis answer.

---

### Segment 3: Key Tradeoffs (1.5 min)
- **SQLite WAL + FTS5 vs Postgres + Redis + Pinecone**: Zero-ops portability vs distributed horizontal scale. Show how `db.py` and `worker.py` isolate storage boundaries.
- **Sublinear TF-IDF + FTS5 RRF vs PyTorch/OpenAI embeddings**: Sub-10ms local search with zero GPU/API key requirement, while keeping an easy swap point for dense vectors.
- **Persistent DB Lease Queue vs In-Memory `asyncio.Queue`**: Survives crashes via `locked_until` lease recovery.

---

### Segment 4: Failure Modes & What's Broken (1 – 1.5 min)
Be candid (Damco loves honesty!):
- **What works well**: Transient vs permanent error separation, SSRF guard on private IPs, FTS5 special-character sanitization, lease recovery.
- **What's broken / limitations**:
  1. Static `httpx` fetcher doesn't execute client-side JS on heavy SPAs (needs optional Playwright fallback).
  2. Scanned image PDFs without a text layer fail extraction and go to DLQ (needs OCR stage).
  3. TF-IDF lacks pure conceptual synonym recall without dense embeddings.

---

## 20-Minute Live Discussion Prep (Common Damco Questions)

### Q1: "Why did you use SQLite FTS5 + TF-IDF instead of ChromaDB / Pinecone / OpenAI?"
> "Two reasons: reliability and scoping. A local-first tool shouldn't require Docker, Postgres, Redis, and paid API keys just to run `pytest` or index 500 tabs. SQLite WAL + FTS5 gives me ACID transactions, crash-safe job leases, and BM25 in one file. And because BM25 struggles with vocabulary spread while pure vectors struggle with exact identifiers like `HTTP_429`, fusing BM25 and sparse TF-IDF via Reciprocal Rank Fusion (`1/(60+rank)`) works offline in <10ms—and the synthesis module already supports an optional OpenAI-compatible LLM with automatic fallback."

### Q2: "Can you add a small feature while sharing your screen?"
Easy 5-minute live feature ideas you can implement confidently:
1. **Export Vault to Markdown Bundle (`GET /api/export`)**: Add a route in `backend/app/api/routes.py` that streams a combined Markdown archive of all `READY` documents.
2. **Reading Time / Domain Filter in Search**: Add a `domain` query parameter to `HybridSearchEngine.search()` in `backend/app/search/hybrid.py` and expose it in `GET /api/search`.
3. **Stale Link Re-Check Job**: Add `POST /api/documents/{id}/refresh` to re-enqueue a document's `canonical_url` and update its `content_hash`.

---

## Submission Command (from `damcogroup.com/build-at-damco`)

- **To**: `hiring@damcogroup.com`
- **Subject**: `Builder Challenge - [Your Name] - Track A`
- **Include**:
  - Unlisted YouTube link (5–10 min walkthrough)
  - Public GitHub repository link
  - 2–3 line bio about what you build
