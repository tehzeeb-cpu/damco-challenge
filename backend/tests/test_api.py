from io import BytesIO
import httpx
import pytest
from pypdf import PdfWriter

from app.main import create_app
from tests.conftest import make_mock_transport


@pytest.mark.asyncio
async def test_end_to_end_api_flow(temp_settings):
    app = create_app(temp_settings, start_worker=False, transport=make_mock_transport())
    worker = app.state.worker

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        health_res = await client.get("/api/health")
        assert health_res.status_code == 200
        assert health_res.json()["status"] == "ok"

        seed_res = await client.post("/api/demo/seed")
        assert seed_res.status_code == 200
        assert len(seed_res.json()) == 6

        # Upload a Markdown file
        md_res = await client.post(
            "/api/ingest/file",
            files={"file": ("runbook.md", b"# Incident Runbook\nCheck circuit breaker metrics first.", "text/markdown")},
            data={"tags": "ops,runbook"},
        )
        assert md_res.status_code == 200

        # Upload a minimal valid PDF (no text page -> verifies clean DLQ error handling for scanned PDFs)
        pdf_buf = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.write(pdf_buf)
        pdf_res = await client.post(
            "/api/ingest/file",
            files={"file": ("scanned.pdf", pdf_buf.getvalue(), "application/pdf")},
            data={"tags": "pdf"},
        )
        assert pdf_res.status_code == 200

        # Set & delete a fault rule
        fault_res = await client.post(
            "/api/resilience/faults",
            json={"domain_pattern": "slow.example", "mode": "TIMEOUT", "remaining_hits": 2},
        )
        assert fault_res.status_code == 200
        assert fault_res.json()["mode"] == "TIMEOUT"

        await worker.process_until_idle()

        search_res = await client.get("/api/search", params={"q": "PgBouncer connection pool"})
        assert search_res.status_code == 200
        payload = search_res.json()
        assert payload["total_documents"] == 7
        assert len(payload["hits"]) >= 1
        assert "PgBouncer" in payload["hits"][0]["document"]["title"]

        # Verify blank PDF routed to DEAD_LETTER cleanly instead of crashing worker
        dlq_res = await client.get("/api/jobs", params={"state": "DEAD_LETTER"})
        assert dlq_res.status_code == 200
        dlq_jobs = dlq_res.json()
        assert any(j["raw_source"] == "scanned.pdf" and j["error_code"] == "EXTRACTION_ERROR" for j in dlq_jobs)

        # Delete first document and confirm removal
        doc_id = payload["hits"][0]["document"]["id"]
        del_res = await client.delete(f"/api/documents/{doc_id}")
        assert del_res.status_code == 200
        get_deleted = await client.get(f"/api/documents/{doc_id}")
        assert get_deleted.status_code == 404
