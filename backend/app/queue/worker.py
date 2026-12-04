import asyncio
import base64
import json
import random
import sqlite3
import time
import uuid

from app.config import Settings
from app.db import Database, utc_now_iso
from app.ingestion.extractors import (
    ExtractedContent,
    extract_html,
    extract_pdf,
    extract_plain_or_markdown,
)
from app.ingestion.fetcher import FetchError, ResilientFetcher
from app.ingestion.normalizer import canonicalize_url, compute_content_hash
from app.models import JobResponse, JobState, SourceType
from app.resilience.circuit_breaker import CircuitBreakerManager, CircuitBreakerOpenError
from app.resilience.rate_limiter import DomainRateLimiter
from app.search.hybrid import compute_tf_vector


class IngestionWorkerPool:
    """
    Persistent SQLite-backed asynchronous worker pool with:
    - Lease-based crash recovery (`locked_until`)
    - Exponential backoff + jitter
    - Per-domain Token Bucket rate limiting & Circuit Breaker
    - URL + Content-Hash deduplication
    - Dead-Letter Queue (DLQ) & live SSE event broadcasting
    """

    def __init__(
        self,
        db: Database,
        settings: Settings,
        fetcher: ResilientFetcher,
        rate_limiter: DomainRateLimiter,
        circuit_breaker: CircuitBreakerManager,
    ) -> None:
        self.db = db
        self.settings = settings
        self.fetcher = fetcher
        self.rate_limiter = rate_limiter
        self.circuit_breaker = circuit_breaker

        self._running = False
        self._tasks: list[asyncio.Task[None]] = []
        self._wake_event = asyncio.Event()
        self._subscribers: set[asyncio.Queue[dict]] = set()

    @property
    def is_running(self) -> bool:
        return self._running

    def subscribe(self) -> asyncio.Queue[dict]:
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict]) -> None:
        self._subscribers.discard(q)

    def _emit_event(self, event_type: str, payload: dict) -> None:
        event = {"type": event_type, "timestamp": utc_now_iso(), "payload": payload}
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._tasks = [
            asyncio.create_task(self._worker_loop(idx), name=f"recallgrid-worker-{idx}")
            for idx in range(self.settings.worker_concurrency)
        ]

    async def stop(self) -> None:
        self._running = False
        self._wake_event.set()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []

    def _row_to_job(self, row: sqlite3.Row) -> JobResponse:
        return JobResponse(
            id=row["id"],
            source_type=SourceType(row["source_type"]),
            raw_source=row["raw_source"],
            canonical_url=row["canonical_url"],
            domain=row["domain"],
            state=JobState(row["state"]),
            attempt_count=row["attempt_count"],
            max_attempts=row["max_attempts"],
            next_run_at=row["next_run_at"],
            last_error=row["last_error"],
            error_code=row["error_code"],
            document_id=row["document_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def enqueue_urls(self, urls: list[str], tags: list[str] | None = None) -> list[JobResponse]:
        now_iso = utc_now_iso()
        now_ts = time.time()
        clean_tags = sorted({t.strip().lower() for t in (tags or []) if t.strip()})
        created_jobs: list[JobResponse] = []

        with self.db.connection() as conn:
            for raw in urls:
                raw_trimmed = raw.strip()
                if not raw_trimmed:
                    continue
                job_id = str(uuid.uuid4())
                try:
                    canonical, domain = canonicalize_url(raw_trimmed)
                except ValueError as exc:
                    conn.execute(
                        """
                        INSERT INTO ingestion_jobs (
                            id, source_type, raw_source, canonical_url, domain, payload_json,
                            state, attempt_count, max_attempts, next_run_at, last_error, error_code,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, NULL, NULL, ?, 'DEAD_LETTER', 1, ?, ?, ?, 'INVALID_URL', ?, ?)
                        """,
                        (
                            job_id,
                            SourceType.URL.value,
                            raw_trimmed,
                            json.dumps({"tags": clean_tags}),
                            self.settings.default_max_attempts,
                            now_ts,
                            str(exc),
                            now_iso,
                            now_iso,
                        ),
                    )
                    row = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job_id,)).fetchone()
                    job = self._row_to_job(row)
                    created_jobs.append(job)
                    self._emit_event("job_updated", job.model_dump())
                    continue

                # Fast-path check for an already indexed document with the exact same canonical URL
                existing = conn.execute(
                    "SELECT id FROM documents WHERE canonical_url = ?",
                    (canonical,),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        INSERT INTO ingestion_jobs (
                            id, source_type, raw_source, canonical_url, domain, payload_json,
                            state, attempt_count, max_attempts, next_run_at, document_id,
                            last_error, error_code, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'DEDUPED', 0, ?, ?, ?, 'Already archived (canonical URL match)', 'DUPLICATE_URL', ?, ?)
                        """,
                        (
                            job_id,
                            SourceType.URL.value,
                            raw_trimmed,
                            canonical,
                            domain,
                            json.dumps({"tags": clean_tags}),
                            self.settings.default_max_attempts,
                            now_ts,
                            existing["id"],
                            now_iso,
                            now_iso,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO ingestion_jobs (
                            id, source_type, raw_source, canonical_url, domain, payload_json,
                            state, attempt_count, max_attempts, next_run_at, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?, ?, ?)
                        """,
                        (
                            job_id,
                            SourceType.URL.value,
                            raw_trimmed,
                            canonical,
                            domain,
                            json.dumps({"tags": clean_tags}),
                            self.settings.default_max_attempts,
                            now_ts,
                            now_iso,
                            now_iso,
                        ),
                    )
                row = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job_id,)).fetchone()
                job = self._row_to_job(row)
                created_jobs.append(job)
                self._emit_event("job_updated", job.model_dump())

        self._wake_event.set()
        return created_jobs

    def enqueue_note(
        self,
        title: str,
        content: str,
        source_url: str | None = None,
        tags: list[str] | None = None,
    ) -> JobResponse:
        now_iso = utc_now_iso()
        now_ts = time.time()
        job_id = str(uuid.uuid4())
        clean_tags = sorted({t.strip().lower() for t in (tags or []) if t.strip()})
        canonical: str | None = None
        domain: str | None = None
        if source_url and source_url.strip():
            canonical, domain = canonicalize_url(source_url)

        payload = {"title": title.strip(), "content": content, "tags": clean_tags}
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO ingestion_jobs (
                    id, source_type, raw_source, canonical_url, domain, payload_json,
                    state, attempt_count, max_attempts, next_run_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    SourceType.NOTE.value,
                    title.strip(),
                    canonical,
                    domain,
                    json.dumps(payload),
                    self.settings.default_max_attempts,
                    now_ts,
                    now_iso,
                    now_iso,
                ),
            )
            row = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job_id,)).fetchone()
            job = self._row_to_job(row)
        self._emit_event("job_updated", job.model_dump())
        self._wake_event.set()
        return job

    def enqueue_file(
        self,
        filename: str,
        raw_bytes: bytes,
        tags: list[str] | None = None,
    ) -> JobResponse:
        now_iso = utc_now_iso()
        now_ts = time.time()
        job_id = str(uuid.uuid4())
        lower = filename.lower()
        source_type = SourceType.PDF if lower.endswith(".pdf") else SourceType.MARKDOWN
        clean_tags = sorted({t.strip().lower() for t in (tags or []) if t.strip()})
        payload = {
            "filename": filename,
            "data_b64": base64.b64encode(raw_bytes).decode("ascii"),
            "tags": clean_tags,
        }

        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO ingestion_jobs (
                    id, source_type, raw_source, canonical_url, domain, payload_json,
                    state, attempt_count, max_attempts, next_run_at, created_at, updated_at
                ) VALUES (?, ?, ?, NULL, NULL, ?, 'PENDING', 0, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    source_type.value,
                    filename,
                    json.dumps(payload),
                    self.settings.default_max_attempts,
                    now_ts,
                    now_iso,
                    now_iso,
                ),
            )
            row = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job_id,)).fetchone()
            job = self._row_to_job(row)
        self._emit_event("job_updated", job.model_dump())
        self._wake_event.set()
        return job

    def retry_job(self, job_id: str) -> JobResponse | None:
        now_iso = utc_now_iso()
        now_ts = time.time()
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return None
            if row["domain"]:
                self.circuit_breaker.reset_domain(row["domain"])
            conn.execute(
                """
                UPDATE ingestion_jobs
                SET state = 'PENDING',
                    attempt_count = 0,
                    next_run_at = ?,
                    locked_until = NULL,
                    last_error = NULL,
                    error_code = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (now_ts, now_iso, job_id),
            )
            updated = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job_id,)).fetchone()
            job = self._row_to_job(updated)
        self._emit_event("job_updated", job.model_dump())
        self._wake_event.set()
        return job

    def retry_all_dead_letter(self) -> int:
        now_iso = utc_now_iso()
        now_ts = time.time()
        with self.db.connection() as conn:
            dlq_rows = conn.execute(
                "SELECT id, domain FROM ingestion_jobs WHERE state = 'DEAD_LETTER'"
            ).fetchall()
            if not dlq_rows:
                return 0
            for r in dlq_rows:
                if r["domain"]:
                    self.circuit_breaker.reset_domain(r["domain"])
            conn.execute(
                """
                UPDATE ingestion_jobs
                SET state = 'PENDING',
                    attempt_count = 0,
                    next_run_at = ?,
                    locked_until = NULL,
                    last_error = NULL,
                    error_code = NULL,
                    updated_at = ?
                WHERE state = 'DEAD_LETTER'
                """,
                (now_ts, now_iso),
            )
        self._wake_event.set()
        self._emit_event("dlq_requeued", {"count": len(dlq_rows)})
        return len(dlq_rows)

    def _claim_next_job(self) -> sqlite3.Row | None:
        now_ts = time.time()
        now_iso = utc_now_iso()
        lease_until = now_ts + self.settings.job_lease_timeout_sec

        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    """
                    SELECT * FROM ingestion_jobs
                    WHERE (state IN ('PENDING', 'RETRY_SCHEDULED') AND next_run_at <= ?)
                       OR (state IN ('FETCHING', 'EXTRACTING', 'INDEXING') AND locked_until IS NOT NULL AND locked_until < ?)
                    ORDER BY next_run_at ASC, created_at ASC
                    LIMIT 1
                    """,
                    (now_ts, now_ts),
                ).fetchone()
                if not row:
                    conn.execute("COMMIT")
                    return None

                next_stage = (
                    JobState.FETCHING.value
                    if row["source_type"] == SourceType.URL.value
                    else JobState.EXTRACTING.value
                )
                conn.execute(
                    """
                    UPDATE ingestion_jobs
                    SET state = ?,
                        locked_until = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (next_stage, lease_until, now_iso, row["id"]),
                )
                claimed = conn.execute(
                    "SELECT * FROM ingestion_jobs WHERE id = ?",
                    (row["id"],),
                ).fetchone()
                conn.execute("COMMIT")
                return claimed
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def _update_job_state(
        self,
        job_id: str,
        state: JobState,
        *,
        attempt_count: int | None = None,
        next_run_at: float | None = None,
        last_error: str | None = None,
        error_code: str | None = None,
        document_id: str | None = None,
        clear_lease: bool = False,
    ) -> JobResponse:
        now_iso = utc_now_iso()
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job_id,)).fetchone()
            new_attempts = row["attempt_count"] if attempt_count is None else attempt_count
            new_next_run = row["next_run_at"] if next_run_at is None else next_run_at
            new_locked = None if clear_lease else row["locked_until"]
            conn.execute(
                """
                UPDATE ingestion_jobs
                SET state = ?,
                    attempt_count = ?,
                    next_run_at = ?,
                    locked_until = ?,
                    last_error = ?,
                    error_code = ?,
                    document_id = COALESCE(?, document_id),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    state.value,
                    new_attempts,
                    new_next_run,
                    new_locked,
                    last_error,
                    error_code,
                    document_id,
                    now_iso,
                    job_id,
                ),
            )
            updated = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job_id,)).fetchone()
            job = self._row_to_job(updated)
        self._emit_event("job_updated", job.model_dump())
        return job

    def _reschedule_deferred(self, job_id: str, delay_sec: float, reason: str, code: str) -> None:
        """Defer execution (rate limit / open circuit) without consuming a retry attempt."""
        self._update_job_state(
            job_id,
            JobState.RETRY_SCHEDULED,
            next_run_at=time.time() + max(0.1, delay_sec),
            last_error=reason,
            error_code=code,
            clear_lease=True,
        )

    def _handle_failure(
        self,
        job: sqlite3.Row,
        error_msg: str,
        error_code: str,
        retryable: bool,
    ) -> None:
        next_attempt = int(job["attempt_count"]) + 1
        max_attempts = int(job["max_attempts"])

        if retryable and next_attempt < max_attempts:
            backoff = min(
                self.settings.max_retry_delay_sec,
                self.settings.base_retry_delay_sec * (2 ** (next_attempt - 1)),
            )
            jitter = random.uniform(0.0, 0.35 * backoff)
            delay = backoff + jitter
            self._update_job_state(
                job["id"],
                JobState.RETRY_SCHEDULED,
                attempt_count=next_attempt,
                next_run_at=time.time() + delay,
                last_error=f"{error_msg} (retry {next_attempt}/{max_attempts} in {delay:.1f}s)",
                error_code=error_code,
                clear_lease=True,
            )
        else:
            self._update_job_state(
                job["id"],
                JobState.DEAD_LETTER,
                attempt_count=next_attempt,
                last_error=error_msg,
                error_code=error_code,
                clear_lease=True,
            )

    def _persist_document(
        self,
        job: sqlite3.Row,
        extracted: ExtractedContent,
        tags: list[str],
    ) -> tuple[str, bool]:
        """
        Persist document + FTS5 index atomically, enforcing content-hash deduplication.
        Returns (document_id, was_deduped).
        """
        content_hash = compute_content_hash(extracted.content)
        now_iso = utc_now_iso()
        tfidf = compute_tf_vector(extracted.title, extracted.content, tags)

        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT id FROM documents WHERE content_hash = ? OR (canonical_url IS NOT NULL AND canonical_url = ?)",
                    (content_hash, job["canonical_url"]),
                ).fetchone()
                if existing:
                    conn.execute("COMMIT")
                    return existing["id"], True

                doc_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO documents (
                        id, source_type, raw_source, canonical_url, domain,
                        title, content, summary, content_hash, word_count,
                        tags_json, tfidf_json, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'READY', ?, ?)
                    """,
                    (
                        doc_id,
                        job["source_type"],
                        job["raw_source"],
                        job["canonical_url"],
                        job["domain"],
                        extracted.title,
                        extracted.content,
                        extracted.summary,
                        content_hash,
                        extracted.word_count,
                        json.dumps(tags),
                        json.dumps(tfidf),
                        now_iso,
                        now_iso,
                    ),
                )
                conn.execute(
                    "INSERT INTO documents_fts (doc_id, title, content, tags) VALUES (?, ?, ?, ?)",
                    (doc_id, extracted.title, extracted.content, " ".join(tags)),
                )
                conn.execute("COMMIT")
                return doc_id, False
            except Exception:
                conn.execute("ROLLBACK")
                raise

    async def process_job(self, job: sqlite3.Row) -> None:
        job_id = job["id"]
        source_type = SourceType(job["source_type"])
        payload = json.loads(job["payload_json"] or "{}")
        tags: list[str] = payload.get("tags", [])

        self._emit_event("job_updated", self._row_to_job(job).model_dump())

        try:
            if source_type == SourceType.URL:
                domain = job["domain"] or ""
                canonical_url = job["canonical_url"] or job["raw_source"]

                try:
                    self.circuit_breaker.before_request(domain)
                except CircuitBreakerOpenError as exc:
                    self._reschedule_deferred(job_id, exc.retry_after_sec, str(exc), "CIRCUIT_OPEN")
                    return

                allowed, wait_sec = await self.rate_limiter.try_acquire(domain)
                if not allowed:
                    self._reschedule_deferred(
                        job_id,
                        wait_sec,
                        f"Domain rate limit reached for {domain}; backing off {wait_sec:.2f}s",
                        "RATE_LIMITED",
                    )
                    return

                try:
                    fetch_res = await self.fetcher.fetch(canonical_url)
                except FetchError as exc:
                    if exc.retryable:
                        self.circuit_breaker.record_failure(domain, str(exc))
                    self._handle_failure(job, str(exc), exc.error_code, exc.retryable)
                    return

                self.circuit_breaker.record_success(domain)
                self._update_job_state(job_id, JobState.EXTRACTING)

                if "pdf" in fetch_res.content_type or canonical_url.lower().endswith(".pdf"):
                    extracted = extract_pdf(fetch_res.body, canonical_url)
                elif "text/plain" in fetch_res.content_type or "markdown" in fetch_res.content_type:
                    extracted = extract_plain_or_markdown(
                        fetch_res.body.decode("utf-8", errors="replace"),
                        canonical_url,
                    )
                else:
                    extracted = extract_html(fetch_res.body, canonical_url)

            elif source_type == SourceType.PDF:
                raw_bytes = base64.b64decode(payload["data_b64"])
                extracted = extract_pdf(raw_bytes, payload.get("filename", job["raw_source"]))

            elif source_type == SourceType.MARKDOWN:
                raw_bytes = base64.b64decode(payload["data_b64"])
                extracted = extract_plain_or_markdown(
                    raw_bytes.decode("utf-8", errors="replace"),
                    payload.get("filename", job["raw_source"]),
                )

            else:  # NOTE
                extracted = extract_plain_or_markdown(
                    payload["content"],
                    payload.get("title", job["raw_source"]),
                )

            self._update_job_state(job_id, JobState.INDEXING)
            doc_id, deduped = self._persist_document(job, extracted, tags)
            if deduped:
                self._update_job_state(
                    job_id,
                    JobState.DEDUPED,
                    document_id=doc_id,
                    last_error="Skipped duplicate content (SHA-256 or URL match)",
                    error_code="DUPLICATE_CONTENT",
                    clear_lease=True,
                )
            else:
                self._update_job_state(
                    job_id,
                    JobState.READY,
                    document_id=doc_id,
                    last_error=None,
                    error_code=None,
                    clear_lease=True,
                )
                self._emit_event("document_indexed", {"document_id": doc_id, "title": extracted.title})

        except ValueError as exc:
            self._handle_failure(job, str(exc), "EXTRACTION_ERROR", retryable=False)
        except Exception as exc:
            self._handle_failure(job, f"Unexpected worker error: {exc}", "INTERNAL_ERROR", retryable=True)

    async def process_once(self) -> bool:
        job = self._claim_next_job()
        if not job:
            return False
        await self.process_job(job)
        return True

    async def process_until_idle(self, max_steps: int = 50) -> int:
        """Drain all currently runnable jobs (useful in deterministic tests)."""
        processed = 0
        while processed < max_steps:
            did_work = await self.process_once()
            if not did_work:
                break
            processed += 1
        return processed

    async def _worker_loop(self, worker_idx: int) -> None:
        while self._running:
            try:
                did_work = await self.process_once()
                if did_work:
                    continue
                try:
                    await asyncio.wait_for(
                        self._wake_event.wait(),
                        timeout=self.settings.worker_poll_interval_sec,
                    )
                    self._wake_event.clear()
                except asyncio.TimeoutError:
                    pass
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(self.settings.worker_poll_interval_sec)
