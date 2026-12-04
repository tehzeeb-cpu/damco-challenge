import time

from app.db import Database
from app.models import BreakerState, DomainHealthResponse


class CircuitBreakerOpenError(RuntimeError):
    """Raised when a domain circuit is OPEN and cool-down has not elapsed."""

    def __init__(self, domain: str, retry_after_sec: float) -> None:
        self.domain = domain
        self.retry_after_sec = retry_after_sec
        super().__init__(
            f"Circuit breaker OPEN for '{domain}'. Retry after {retry_after_sec:.1f}s."
        )


class CircuitBreakerManager:
    """
    SQLite-persisted per-domain Circuit Breaker (CLOSED -> OPEN -> HALF_OPEN).

    Protects worker capacity when an upstream domain is failing repeatedly.
    """

    def __init__(
        self,
        db: Database,
        failure_threshold: int = 3,
        reset_timeout_sec: float = 15.0,
    ) -> None:
        self.db = db
        self.failure_threshold = failure_threshold
        self.reset_timeout_sec = reset_timeout_sec

    def _ensure_domain_row(self, conn, domain: str) -> None:
        conn.execute(
            """
            INSERT OR IGNORE INTO domain_health (
                domain, breaker_state, failure_count, opened_at, last_error, total_requests, total_failures
            ) VALUES (?, 'CLOSED', 0, NULL, NULL, 0, 0)
            """,
            (domain,),
        )

    def before_request(self, domain: str) -> BreakerState:
        """
        Check whether a request to `domain` is allowed.
        Transitions OPEN -> HALF_OPEN if cooldown has elapsed.
        """
        now = time.time()
        with self.db.connection() as conn:
            self._ensure_domain_row(conn, domain)
            row = conn.execute(
                "SELECT breaker_state, opened_at FROM domain_health WHERE domain = ?",
                (domain,),
            ).fetchone()
            state = BreakerState(row["breaker_state"])
            opened_at = row["opened_at"]

            if state == BreakerState.OPEN:
                elapsed = now - (opened_at or now)
                if elapsed >= self.reset_timeout_sec:
                    conn.execute(
                        "UPDATE domain_health SET breaker_state = 'HALF_OPEN' WHERE domain = ?",
                        (domain,),
                    )
                    return BreakerState.HALF_OPEN
                raise CircuitBreakerOpenError(domain, self.reset_timeout_sec - elapsed)

            return state

    def record_success(self, domain: str) -> None:
        with self.db.connection() as conn:
            self._ensure_domain_row(conn, domain)
            conn.execute(
                """
                UPDATE domain_health
                SET breaker_state = 'CLOSED',
                    failure_count = 0,
                    opened_at = NULL,
                    last_error = NULL,
                    total_requests = total_requests + 1
                WHERE domain = ?
                """,
                (domain,),
            )

    def record_failure(self, domain: str, error_msg: str) -> BreakerState:
        now = time.time()
        with self.db.connection() as conn:
            self._ensure_domain_row(conn, domain)
            row = conn.execute(
                "SELECT breaker_state, failure_count FROM domain_health WHERE domain = ?",
                (domain,),
            ).fetchone()
            current_state = BreakerState(row["breaker_state"])
            new_failures = int(row["failure_count"]) + 1

            if current_state == BreakerState.HALF_OPEN or new_failures >= self.failure_threshold:
                new_state = BreakerState.OPEN
                opened_at = now
            else:
                new_state = BreakerState.CLOSED
                opened_at = None

            conn.execute(
                """
                UPDATE domain_health
                SET breaker_state = ?,
                    failure_count = ?,
                    opened_at = ?,
                    last_error = ?,
                    total_requests = total_requests + 1,
                    total_failures = total_failures + 1
                WHERE domain = ?
                """,
                (new_state.value, new_failures, opened_at, error_msg[:400], domain),
            )
            return new_state

    def reset_domain(self, domain: str) -> None:
        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE domain_health
                SET breaker_state = 'CLOSED', failure_count = 0, opened_at = NULL, last_error = NULL
                WHERE domain = ?
                """,
                (domain,),
            )

    def list_health(self) -> list[DomainHealthResponse]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM domain_health ORDER BY total_failures DESC, total_requests DESC"
            ).fetchall()
            return [
                DomainHealthResponse(
                    domain=row["domain"],
                    breaker_state=BreakerState(row["breaker_state"]),
                    failure_count=row["failure_count"],
                    opened_at=row["opened_at"],
                    last_error=row["last_error"],
                    total_requests=row["total_requests"],
                    total_failures=row["total_failures"],
                )
                for row in rows
            ]
