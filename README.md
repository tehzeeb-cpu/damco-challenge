# RecallGrid — Async Knowledge & Tab Tamer

> **Build At Damco • Track A (Engineers)**  
> A local-first, resilient asynchronous ingestion & hybrid search system built for engineers who drown in open browser tabs, saved PDFs, broken links, and scattered research notes.

---

## 1. The Real Problem

Every week while debugging or designing systems, I accumulate 50–100+ open browser tabs, downloaded PDFs, and ad-hoc notes. Traditional bookmarks break down fast:
- **Links rot (`404` / paywalls)** before you revisit them.
- **Duplicate URLs pile up** (`?utm_source=twitter`, `#section`, mirror domains).
- **Naive batch scrapers fail**: one `429` rate limit or hanging socket stalls the pipeline, and a crash mid-run drops the queue.
- **Bookmarks aren't searchable by body content** when you only remember an error code (`HTTP_429`) or architectural concept weeks later.

**Why this needs a system, not a script:**  
RecallGrid models capture as a **crash-safe asynchronous pipeline** with SQLite WAL lease recovery, per-domain Token Bucket rate limiting, per-domain Circuit Breakers, URL + SHA-256 deduplication, a Dead-Letter Queue (DLQ), live SSE telemetry, and **Hybrid BM25 + Semantic TF-IDF search fused via Reciprocal Rank Fusion (`RRF`)**.

---

## 2. System Architecture

```text
React + Vite Console (SSE Live Telemetry)
   │
   ▼  /api/*
FastAPI REST + SSE Router
   ├──► SQLite WAL Job Queue (BEGIN IMMEDIATE + locked_until leases)
   │       └──► Asyncio Worker Pool (concurrency = 3)
   │               ├── Per-Domain Circuit Breaker (CLOSED -> OPEN -> HALF_OPEN)
   │               ├── Per-Domain Token Bucket Rate Limiter
   │               ├── Resilient Fetcher (SSRF guard, size cap, Fault Simulator)
   │               └── Extractors (HTML, PDF, Markdown) -> URL + SHA-256 Dedup
   │
   └──► Hybrid Search Engine (SQLite FTS5 BM25 + TF-IDF Cosine -> RRF k=60)
           └──► Cited Answer Synthesizer (offline extractive + optional LLM)
```

Read the full deep-dive in [ARCHITECTURE_AND_TRADEOFFS.md](docs/ARCHITECTURE_AND_TRADEOFFS.md) and the video/interview guide in [VIDEO_WALKTHROUGH_SCRIPT.md](docs/VIDEO_WALKTHROUGH_SCRIPT.md).

---

## 3. Core Capabilities

- **Multi-Modal Ingestion**: Batch URL / tab dumps, `.pdf` / `.md` / `.txt` uploads, quick notes, and a 1-click **Offline Engineering Vault** seed.
- **URL Canonicalization & Content-Hash Dedup**: Strips `utm_*`, `fbclid`, `gclid`, fragments, trailing slashes, and default ports; deduplicates identical body text across mirror URLs via `SHA-256`.
- **Resilience Primitives**:
  - **Per-Domain Token Bucket** prevents bursting upstream hosts.
  - **Per-Domain Circuit Breaker** (`CLOSED -> OPEN -> HALF_OPEN`) isolates failing domains without burning retry budgets on queued jobs.
  - **Error Classification**: Transient errors (`429`, `5xx`, `TIMEOUT`) use exponential backoff + jitter; permanent errors (`404`, `SSRF_BLOCKED`, empty/scanned PDF) route straight to the **Dead-Letter Queue** with structured error codes and 1-click replay.
- **Interactive Failure-Mode Simulator**: Inject `HTTP_429`, `HTTP_500`, `TIMEOUT`, `LINK_ROT_404`, or `CORRUPT_BODY` directly from the UI to observe resilience live.
- **Hybrid Search (BM25 + Semantic RRF)**: Combines SQLite FTS5 exact lexical matches (with FTS5 special-character sanitization) and TF-IDF cosine similarity via Reciprocal Rank Fusion, returning `[1]`, `[2]` cited answers.

---

## 4. Quickstart

### Option A: One-Command Launch (Windows PowerShell)
```powershell
.\scripts\dev.ps1
```

### Option B: Manual Setup

**Backend (FastAPI + SQLite WAL + Async Worker):**
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\pytest.exe -v
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

**Frontend (React + TypeScript + Vite):**
```powershell
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** (API docs at **http://127.0.0.1:8000/docs**).

### Run End-to-End Smoke Test (Offline)
```powershell
.\backend\.venv\Scripts\python.exe .\scripts\smoke_test.py
```

---

## 5. Project Layout

```text
damco-builder-challenge/
├── backend/
│   ├── app/
│   │   ├── api/            # REST endpoints + SSE event stream
│   │   ├── ingestion/      # URL canonicalizer, extractors, SSRF-safe fetcher
│   │   ├── queue/          # SQLite WAL lease queue & asyncio worker pool
│   │   ├── resilience/     # Per-domain token bucket & circuit breaker
│   │   ├── search/         # FTS5 BM25 + TF-IDF RRF search & cited synthesis
│   │   ├── config.py       # Pydantic Settings (RECALLGRID_* env vars)
│   │   ├── db.py           # SQLite WAL + FTS5 schema
│   │   ├── main.py         # FastAPI app & lifespan
│   │   └── models.py       # Pydantic domain schemas
│   └── tests/              # Unit & integration pytest suite
├── frontend/               # React 18 + TypeScript + Vite console
├── docs/                   # Architecture, tradeoffs & video script
└── scripts/                # dev.ps1 & smoke_test.py
```
