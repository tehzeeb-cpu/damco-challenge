import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from app.models import (
    DocumentDetail,
    DocumentSummary,
    DomainHealthResponse,
    FaultMode,
    FaultRuleRequest,
    FaultRuleResponse,
    IngestNoteRequest,
    IngestUrlsRequest,
    JobResponse,
    JobState,
    SearchResponse,
    SourceType,
    SystemStatsResponse,
)
from app.search.synthesizer import synthesize_answer

router = APIRouter(prefix="/api")

DEMO_NOTES = [
    {
        "title": "PostgreSQL Connection Pool Exhaustion & PgBouncer Transaction Pooling",
        "source_url": "https://engineering.notes/postgres-pgbouncer-pooling?utm_source=demo",
        "tags": ["postgres", "database", "reliability"],
        "content": (
            "When Python FastAPI workers scale horizontally without a connection pooler, "
            "Postgres hits max_connections rapidly and spikes context-switching overhead. "
            "Using PgBouncer in transaction pooling mode multiplexes hundreds of app connections "
            "onto a small pool of backend Postgres processes. Watch out for prepared statements "
            "and session-level SET variables which break under transaction pooling unless disabled."
        ),
    },
    {
        "title": "Circuit Breakers vs Retries: Avoiding Retry Storms in Microservices",
        "source_url": "https://architecture.notes/circuit-breaker-retry-storms",
        "tags": ["resilience", "distributed-systems", "architecture"],
        "content": (
            "Blind retries amplify outages: if an upstream service degrades from 20ms to 5s latency, "
            "3x immediate retries triple the load on a dying node. Always pair exponential backoff "
            "with jitter and a per-domain circuit breaker (CLOSED -> OPEN -> HALF_OPEN). "
            "Fail fast when OPEN, and reserve retries strictly for transient 429 or 5xx errors—never 404."
        ),
    },
    {
        "title": "Hybrid Search with BM25 and Reciprocal Rank Fusion (RRF)",
        "source_url": "https://search.notes/hybrid-bm25-rrf",
        "tags": ["search", "rag", "sqlite"],
        "content": (
            "Pure vector search struggles with exact error codes like ECONNREFUSED or HTTP_429, "
            "while pure keyword BM25 misses conceptual synonyms. Running SQLite FTS5 BM25 alongside "
            "sparse TF-IDF or dense embeddings and merging ranks via Reciprocal Rank Fusion "
            "RRF(d) = sum(1 / (60 + rank)) gives robust recall without brittle score-normalization magic."
        ),
    },
    {
        "title": "SQLite WAL Mode and Lease-Based Background Job Queues",
        "source_url": "https://systems.notes/sqlite-wal-job-queue",
        "tags": ["sqlite", "queues", "backend"],
        "content": (
            "Enabling PRAGMA journal_mode=WAL allows concurrent readers while a single writer commits. "
            "For local-first ingestion systems, storing jobs in SQLite with BEGIN IMMEDIATE atomic claiming "
            "and a locked_until lease timestamp ensures that if a worker crashes mid-flight, another worker "
            "reclaims expired leases on startup without losing queued tabs or PDFs."
        ),
    },
    {
        "title": "Canonical URL Normalization and Content-Hash Deduplication",
        "source_url": "https://scraping.notes/url-canonicalization-sha256",
        "tags": ["deduplication", "ingestion", "hashing"],
        "content": (
            "Engineers frequently bookmark the same article twice—once from Twitter with ?utm_source=twitter "
            "and once from Hacker News with #comments. Stripping utm_* tracking parameters, normalizing trailing "
            "slashes, and computing a SHA-256 content hash over whitespace-normalized text prevents index bloat "
            "even when identical content is hosted under mirror URLs."
        ),
    },
    {
        "title": "Why Dead-Letter Queues Need Replayability and Error Classification",
        "source_url": "https://ops.notes/dead-letter-queue-replay",
        "tags": ["observability", "queues", "operations"],
        "content": (
            "Dropping failed background jobs silently destroys user trust. Separating transient errors "
            "(429 rate limits, 503 timeouts) from permanent errors (404 link rot, SSRF block, empty PDF) "
            "routes unrecoverable items straight to a Dead-Letter Queue with structured error codes so "
            "operators can inspect root causes and trigger one-click replay after fixing upstream issues."
        ),
    },
]


def _get_services(request: Request):
    return request.app.state


@router.get("/health")
async def health(request: Request) -> dict:
    st = _get_services(request)
    return {
        "status": "ok",
        "app": st.settings.app_name,
        "version": st.settings.app_version,
        "worker_running": st.worker.is_running,
    }


@router.get("/stats", response_model=SystemStatsResponse)
async def stats(request: Request) -> SystemStatsResponse:
    st = _get_services(request)
    with st.db.connection() as conn:
        doc_count = conn.execute("SELECT COUNT(*) AS c FROM documents").fetchone()["c"]
        job_rows = conn.execute(
            "SELECT state, COUNT(*) AS c FROM ingestion_jobs GROUP BY state"
        ).fetchall()
        open_breakers = conn.execute(
            "SELECT COUNT(*) AS c FROM domain_health WHERE breaker_state = 'OPEN'"
        ).fetchone()["c"]
        fault_count = conn.execute(
            "SELECT COUNT(*) AS c FROM fault_rules WHERE mode != 'NONE'"
        ).fetchone()["c"]

    return SystemStatsResponse(
        total_documents=doc_count,
        jobs_by_state={row["state"]: row["c"] for row in job_rows},
        open_breakers=open_breakers,
        active_fault_rules=fault_count,
        worker_running=st.worker.is_running,
        metadata={
            "worker_concurrency": st.settings.worker_concurrency,
            "rate_limit_capacity": st.settings.rate_limit_capacity,
            "circuit_failure_threshold": st.settings.circuit_failure_threshold,
        },
    )


@router.post("/ingest/urls", response_model=list[JobResponse])
async def ingest_urls(payload: IngestUrlsRequest, request: Request) -> list[JobResponse]:
    st = _get_services(request)
    return st.worker.enqueue_urls(payload.urls, payload.tags)


@router.post("/ingest/note", response_model=JobResponse)
async def ingest_note(payload: IngestNoteRequest, request: Request) -> JobResponse:
    st = _get_services(request)
    try:
        return st.worker.enqueue_note(
            title=payload.title,
            content=payload.content,
            source_url=payload.source_url,
            tags=payload.tags,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/ingest/file", response_model=JobResponse)
async def ingest_file(
    request: Request,
    file: UploadFile = File(...),
    tags: str = Form(default=""),
) -> JobResponse:
    st = _get_services(request)
    filename = file.filename or "untitled.txt"
    lower = filename.lower()
    if not (lower.endswith(".pdf") or lower.endswith(".md") or lower.endswith(".txt")):
        raise HTTPException(
            status_code=415,
            detail="Supported file types: .pdf, .md, .txt",
        )
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="Uploaded file is empty")
    if len(raw_bytes) > st.settings.max_fetch_bytes:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds size limit")

    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    return st.worker.enqueue_file(filename=filename, raw_bytes=raw_bytes, tags=tag_list)


@router.post("/demo/seed", response_model=list[JobResponse])
async def seed_demo_data(request: Request) -> list[JobResponse]:
    """Load curated engineering notes offline so evaluators can explore hybrid search immediately."""
    st = _get_services(request)
    jobs: list[JobResponse] = []
    for item in DEMO_NOTES:
        jobs.append(
            st.worker.enqueue_note(
                title=item["title"],
                content=item["content"],
                source_url=item["source_url"],
                tags=item["tags"],
            )
        )
    return jobs


@router.get("/jobs", response_model=list[JobResponse])
async def list_jobs(
    request: Request,
    state: JobState | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[JobResponse]:
    st = _get_services(request)
    with st.db.connection() as conn:
        if state is not None:
            rows = conn.execute(
                "SELECT * FROM ingestion_jobs WHERE state = ? ORDER BY created_at DESC LIMIT ?",
                (state.value, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ingestion_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [st.worker._row_to_job(r) for r in rows]


@router.post("/jobs/retry-dlq")
async def retry_all_dlq(request: Request) -> dict:
    st = _get_services(request)
    count = st.worker.retry_all_dead_letter()
    return {"requeued": count}


@router.post("/jobs/{job_id}/retry", response_model=JobResponse)
async def retry_job(job_id: str, request: Request) -> JobResponse:
    st = _get_services(request)
    job = st.worker.retry_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/documents", response_model=list[DocumentSummary])
async def list_documents(
    request: Request,
    tag: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[DocumentSummary]:
    st = _get_services(request)
    with st.db.connection() as conn:
        rows = conn.execute(
            "SELECT * FROM documents ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()

    results: list[DocumentSummary] = []
    for row in rows:
        tags_list = json.loads(row["tags_json"])
        if tag and not any(t.lower() == tag.strip().lower() for t in tags_list):
            continue
        results.append(
            DocumentSummary(
                id=row["id"],
                source_type=SourceType(row["source_type"]),
                raw_source=row["raw_source"],
                canonical_url=row["canonical_url"],
                domain=row["domain"],
                title=row["title"],
                summary=row["summary"],
                word_count=row["word_count"],
                tags=tags_list,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
        )
    return results


@router.get("/documents/{doc_id}", response_model=DocumentDetail)
async def get_document(doc_id: str, request: Request) -> DocumentDetail:
    st = _get_services(request)
    with st.db.connection() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentDetail(
        id=row["id"],
        source_type=SourceType(row["source_type"]),
        raw_source=row["raw_source"],
        canonical_url=row["canonical_url"],
        domain=row["domain"],
        title=row["title"],
        summary=row["summary"],
        content=row["content"],
        content_hash=row["content_hash"],
        word_count=row["word_count"],
        tags=json.loads(row["tags_json"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: str, request: Request) -> dict:
    st = _get_services(request)
    with st.db.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT id FROM documents WHERE id = ?", (doc_id,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise HTTPException(status_code=404, detail="Document not found")
            conn.execute("DELETE FROM documents_fts WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            conn.execute("COMMIT")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return {"deleted": doc_id}


@router.get("/search", response_model=SearchResponse)
async def search_vault(
    request: Request,
    q: str = Query(..., min_length=1, max_length=500),
    limit: int = Query(default=10, ge=1, le=50),
    tag: str | None = Query(default=None),
) -> SearchResponse:
    st = _get_services(request)
    hits, total_docs, latency_ms = st.search_engine.search(query=q, limit=limit, tag=tag)
    answer, citations, mode = await synthesize_answer(q, hits, st.settings)
    return SearchResponse(
        query=q,
        total_documents=total_docs,
        hits=hits,
        answer=answer,
        citations=citations,
        synthesis_mode=mode,
        latency_ms=latency_ms,
    )


@router.get("/resilience/domains", response_model=list[DomainHealthResponse])
async def list_domain_health(request: Request) -> list[DomainHealthResponse]:
    st = _get_services(request)
    return st.circuit_breaker.list_health()


@router.post("/resilience/domains/{domain}/reset")
async def reset_domain_breaker(domain: str, request: Request) -> dict:
    st = _get_services(request)
    st.circuit_breaker.reset_domain(domain)
    return {"domain": domain, "breaker_state": "CLOSED"}


@router.get("/resilience/faults", response_model=list[FaultRuleResponse])
async def list_fault_rules(request: Request) -> list[FaultRuleResponse]:
    st = _get_services(request)
    with st.db.connection() as conn:
        rows = conn.execute("SELECT * FROM fault_rules ORDER BY domain_pattern ASC").fetchall()
    return [
        FaultRuleResponse(
            domain_pattern=row["domain_pattern"],
            mode=FaultMode(row["mode"]),
            remaining_hits=row["remaining_hits"],
        )
        for row in rows
    ]


@router.post("/resilience/faults", response_model=FaultRuleResponse)
async def upsert_fault_rule(payload: FaultRuleRequest, request: Request) -> FaultRuleResponse:
    st = _get_services(request)
    pattern = payload.domain_pattern.strip().lower()
    with st.db.connection() as conn:
        if payload.mode == FaultMode.NONE:
            conn.execute("DELETE FROM fault_rules WHERE domain_pattern = ?", (pattern,))
        else:
            conn.execute(
                """
                INSERT INTO fault_rules (domain_pattern, mode, remaining_hits)
                VALUES (?, ?, ?)
                ON CONFLICT(domain_pattern) DO UPDATE SET
                    mode = excluded.mode,
                    remaining_hits = excluded.remaining_hits
                """,
                (pattern, payload.mode.value, payload.remaining_hits),
            )
    return FaultRuleResponse(
        domain_pattern=pattern,
        mode=payload.mode,
        remaining_hits=payload.remaining_hits,
    )


@router.delete("/resilience/faults/{domain_pattern}")
async def delete_fault_rule(domain_pattern: str, request: Request) -> dict:
    st = _get_services(request)
    with st.db.connection() as conn:
        conn.execute(
            "DELETE FROM fault_rules WHERE domain_pattern = ?",
            (domain_pattern.strip().lower(),),
        )
    return {"deleted": domain_pattern}


@router.get("/events")
async def stream_events(request: Request) -> StreamingResponse:
    """Server-Sent Events stream for real-time job & circuit-breaker UI updates."""
    st = _get_services(request)
    queue = st.worker.subscribe()

    async def event_generator() -> AsyncIterator[str]:
        try:
            yield "event: connected\ndata: {\"status\": \"listening\"}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"event: {event['type']}\ndata: {json.dumps(event['payload'])}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            st.worker.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
