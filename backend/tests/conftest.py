from pathlib import Path
import httpx
import pytest

from app.config import Settings
from app.main import create_app


@pytest.fixture
def temp_settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "test_recallgrid.db",
        worker_concurrency=2,
        worker_poll_interval_sec=0.05,
        job_lease_timeout_sec=5.0,
        default_max_attempts=3,
        base_retry_delay_sec=0.05,
        max_retry_delay_sec=0.2,
        rate_limit_capacity=10.0,
        rate_limit_refill_per_sec=10.0,
        circuit_failure_threshold=2,
        circuit_reset_timeout_sec=0.2,
        fetch_timeout_sec=2.0,
        allow_private_network_fetch=False,
    )


def make_mock_transport(handlers: dict[str, tuple[int, str, bytes]] | None = None) -> httpx.MockTransport:
    routes = handlers or {}

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in routes:
            status, ctype, body = routes[url]
            return httpx.Response(status_code=status, headers={"content-type": ctype}, content=body)
        return httpx.Response(
            status_code=200,
            headers={"content-type": "text/html"},
            content=(
                b"<html><head><title>Default Engineering Article</title></head>"
                b"<body><main><h1>Default Engineering Article</h1>"
                b"<p>Async job queues with SQLite WAL mode and circuit breakers improve system reliability.</p>"
                b"</main></body></html>"
            ),
        )

    return httpx.MockTransport(_handler)


@pytest.fixture
def test_app(temp_settings: Settings):
    transport = make_mock_transport()
    return create_app(temp_settings, start_worker=False, transport=transport)
