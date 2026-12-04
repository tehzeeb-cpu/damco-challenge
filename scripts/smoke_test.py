"""
Standalone smoke test verifying RecallGrid end-to-end without requiring internet access:
- Seeds offline engineering vault
- Tests canonical URL + content-hash deduplication
- Injects simulated HTTP_500 -> Circuit Breaker OPEN -> DLQ -> Replay recovery
- Runs Hybrid BM25 + Semantic RRF search with cited synthesis
"""

import asyncio
from pathlib import Path
import sys
import tempfile

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import httpx

from app.config import Settings
from app.main import create_app
from app.models import FaultMode


async def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Settings(
            db_path=Path(tmp) / "smoke.db",
            base_retry_delay_sec=0.05,
            max_retry_delay_sec=0.1,
            circuit_failure_threshold=2,
            circuit_reset_timeout_sec=0.2,
            default_max_attempts=2,
        )

        def mock_handler(request: httpx.Request) -> httpx.Response:
            html = (
                f"<html><title>Recovered Guide ({request.url.host})</title>"
                f"<body><main><p>Resilient worker queues for {request.url} recover cleanly.</p></main></body></html>"
            ).encode("utf-8")
            return httpx.Response(200, headers={"content-type": "text/html"}, content=html)

        app = create_app(cfg, start_worker=False, transport=httpx.MockTransport(mock_handler))
        worker = app.state.worker

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://smoke"
        ) as client:
            # 1. Seed 6 demo notes
            r = await client.post("/api/demo/seed")
            assert r.status_code == 200

            # 2. Enqueue duplicate canonical URLs
            r = await client.post(
                "/api/ingest/urls",
                json={
                    "urls": [
                        "https://example.org/post?utm_source=hn",
                        "https://example.org/post#comments",
                    ],
                    "tags": ["smoke"],
                },
            )
            assert r.status_code == 200
            await worker.process_until_idle()

            # 3. Inject fault on chaos.org -> verify DLQ -> clear & replay
            await client.post(
                "/api/resilience/faults",
                json={"domain_pattern": "chaos.org", "mode": FaultMode.HTTP_500.value, "remaining_hits": -1},
            )
            await client.post("/api/ingest/urls", json={"urls": ["https://chaos.org/a"], "tags": ["chaos"]})
            for _ in range(5):
                await worker.process_until_idle()
                await asyncio.sleep(0.08)

            dlq = (await client.get("/api/jobs", params={"state": "DEAD_LETTER"})).json()
            assert len(dlq) == 1, f"Expected 1 DLQ job, got {dlq}"

            await client.delete("/api/resilience/faults/chaos.org")
            requeued = (await client.post("/api/jobs/retry-dlq")).json()["requeued"]
            assert requeued == 1
            await worker.process_until_idle()

            # 4. Hybrid search
            search = (await client.get("/api/search", params={"q": "PgBouncer pooling"})).json()
            assert search["total_documents"] == 8
            assert len(search["hits"]) >= 1
            assert "[1]" in search["answer"]

            print("SMOKE TEST PASSED:")
            print(f"  Indexed docs      : {search['total_documents']}")
            print(f"  Top RRF hit       : {search['hits'][0]['document']['title']}")
            print(f"  Search latency    : {search['latency_ms']} ms")
            print(f"  DLQ replay check  : PASSED ({requeued} job recovered)")


if __name__ == "__main__":
    asyncio.run(main())
