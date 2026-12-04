import asyncio
import time
import pytest

from app.main import create_app
from app.models import FaultMode, JobState
from tests.conftest import make_mock_transport


@pytest.mark.asyncio
async def test_url_and_content_hash_deduplication(temp_settings):
    shared_html = (
        b"<html><head><title>Mirror Guide</title></head>"
        b"<body><main><p>Distributed systems rely on idempotency keys and backoff retries.</p></main></body></html>"
    )
    transport = make_mock_transport(
        {
            "https://site-a.example/article": (200, "text/html", shared_html),
            "https://site-b.example/mirror": (200, "text/html", shared_html),
        }
    )
    app = create_app(temp_settings, start_worker=False, transport=transport)
    worker = app.state.worker

    jobs = worker.enqueue_urls(
        [
            "https://site-a.example/article?utm_source=twitter",
            "https://site-a.example/article#section",
            "https://site-b.example/mirror",
        ],
        tags=["distributed"],
    )
    await worker.process_until_idle()

    with app.state.db.connection() as conn:
        docs = conn.execute("SELECT * FROM documents").fetchall()
        job_rows = {r["id"]: r for r in conn.execute("SELECT * FROM ingestion_jobs").fetchall()}

    assert len(docs) == 1
    assert job_rows[jobs[0].id]["state"] == JobState.READY.value
    assert job_rows[jobs[1].id]["state"] == JobState.DEDUPED.value
    assert job_rows[jobs[2].id]["state"] == JobState.DEDUPED.value


@pytest.mark.asyncio
async def test_transient_fault_retries_then_dead_letters_and_replays(temp_settings):
    app = create_app(temp_settings, start_worker=False, transport=make_mock_transport())
    worker = app.state.worker

    # Inject persistent 500 error for flaky.example
    with app.state.db.connection() as conn:
        conn.execute(
            "INSERT INTO fault_rules (domain_pattern, mode, remaining_hits) VALUES ('flaky.example', ?, -1)",
            (FaultMode.HTTP_500.value,),
        )

    [job] = worker.enqueue_urls(["https://flaky.example/post"])
    for _ in range(10):
        await worker.process_until_idle()
        await asyncio.sleep(0.12)

    with app.state.db.connection() as conn:
        row = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job.id,)).fetchone()
    assert row["state"] == JobState.DEAD_LETTER.value
    assert row["error_code"] == "HTTP_500"

    # Clear fault and replay DLQ
    with app.state.db.connection() as conn:
        conn.execute("DELETE FROM fault_rules WHERE domain_pattern = 'flaky.example'")
    requeued = worker.retry_all_dead_letter()
    assert requeued == 1

    await worker.process_until_idle()
    with app.state.db.connection() as conn:
        row_after = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job.id,)).fetchone()
    assert row_after["state"] == JobState.READY.value
    assert row_after["document_id"] is not None


@pytest.mark.asyncio
async def test_permanent_404_and_ssrf_skip_retries_straight_to_dlq(temp_settings):
    transport = make_mock_transport(
        {"https://missing.example/old-link": (404, "text/html", b"Not Found")}
    )
    app = create_app(temp_settings, start_worker=False, transport=transport)
    worker = app.state.worker

    jobs = worker.enqueue_urls(
        ["https://missing.example/old-link", "http://127.0.0.1:8080/internal-admin"]
    )
    await worker.process_until_idle()

    with app.state.db.connection() as conn:
        r_404 = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (jobs[0].id,)).fetchone()
        r_ssrf = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (jobs[1].id,)).fetchone()

    assert r_404["state"] == JobState.DEAD_LETTER.value
    assert r_404["attempt_count"] == 1
    assert r_404["error_code"] == "HTTP_404"

    assert r_ssrf["state"] == JobState.DEAD_LETTER.value
    assert r_ssrf["attempt_count"] == 1
    assert r_ssrf["error_code"] == "SSRF_BLOCKED"


@pytest.mark.asyncio
async def test_expired_lease_recovers_after_worker_crash(temp_settings):
    app = create_app(temp_settings, start_worker=False, transport=make_mock_transport())
    worker = app.state.worker

    [job] = worker.enqueue_urls(["https://recover.example/guide"])
    # Simulate a worker crashing mid-FETCHING with an expired lease timestamp
    with app.state.db.connection() as conn:
        conn.execute(
            "UPDATE ingestion_jobs SET state = 'FETCHING', locked_until = ? WHERE id = ?",
            (time.time() - 60.0, job.id),
        )

    await worker.process_until_idle()
    with app.state.db.connection() as conn:
        recovered = conn.execute("SELECT * FROM ingestion_jobs WHERE id = ?", (job.id,)).fetchone()
    assert recovered["state"] == JobState.READY.value
