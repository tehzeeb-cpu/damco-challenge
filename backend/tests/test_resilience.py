import asyncio
import pytest

from app.db import Database
from app.models import BreakerState
from app.resilience.circuit_breaker import CircuitBreakerManager, CircuitBreakerOpenError
from app.resilience.rate_limiter import DomainRateLimiter


@pytest.mark.asyncio
async def test_token_bucket_rate_limiter_enforces_capacity_and_refills():
    limiter = DomainRateLimiter(capacity=2.0, refill_per_sec=10.0)
    ok1, _ = await limiter.try_acquire("example.com")
    ok2, _ = await limiter.try_acquire("example.com")
    ok3, wait_sec = await limiter.try_acquire("example.com")

    assert ok1 is True
    assert ok2 is True
    assert ok3 is False
    assert wait_sec > 0.0

    await asyncio.sleep(0.12)
    ok4, _ = await limiter.try_acquire("example.com")
    assert ok4 is True


def test_circuit_breaker_lifecycle(tmp_path):
    db = Database(tmp_path / "cb.db")
    db.init_schema()
    cb = CircuitBreakerManager(db=db, failure_threshold=2, reset_timeout_sec=0.15)

    assert cb.before_request("api.example.com") == BreakerState.CLOSED
    assert cb.record_failure("api.example.com", "500") == BreakerState.CLOSED
    assert cb.record_failure("api.example.com", "500") == BreakerState.OPEN

    with pytest.raises(CircuitBreakerOpenError):
        cb.before_request("api.example.com")

    import time

    time.sleep(0.18)
    assert cb.before_request("api.example.com") == BreakerState.HALF_OPEN

    # Failure in HALF_OPEN immediately re-opens circuit
    assert cb.record_failure("api.example.com", "500 again") == BreakerState.OPEN

    time.sleep(0.18)
    assert cb.before_request("api.example.com") == BreakerState.HALF_OPEN
    cb.record_success("api.example.com")
    assert cb.before_request("api.example.com") == BreakerState.CLOSED
