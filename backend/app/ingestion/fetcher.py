import asyncio
from dataclasses import dataclass
import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from app.db import Database
from app.models import FaultMode


class FetchError(RuntimeError):
    """Structured fetch error separating transient retryable failures from permanent ones."""

    def __init__(self, message: str, error_code: str, retryable: bool) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.retryable = retryable


@dataclass
class FetchResult:
    url: str
    content_type: str
    body: bytes
    status_code: int


def _is_private_or_loopback_host(hostname: str) -> bool:
    """Prevent SSRF against local/internal networks unless explicitly allowed."""
    lowered = hostname.lower()
    if lowered in {"localhost", "127.0.0.1", "::1", "0.0.0.0"} or lowered.endswith(".local"):
        return True
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        # Let httpx surface DNS failure naturally as a retryable/network error.
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
            ):
                return True
        except ValueError:
            continue
    return False


class ResilientFetcher:
    """Async HTTP fetcher with SSRF guard, size caps, and fault-injection hooks."""

    def __init__(
        self,
        db: Database,
        timeout_sec: float = 8.0,
        max_bytes: int = 2_500_000,
        allow_private_network: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.db = db
        self.timeout_sec = timeout_sec
        self.max_bytes = max_bytes
        self.allow_private_network = allow_private_network
        self.transport = transport

    def _consume_fault_rule(self, domain: str) -> FaultMode:
        """Check and decrement any active fault-injection rule matching `domain` or `*`."""
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT domain_pattern, mode, remaining_hits
                FROM fault_rules
                WHERE domain_pattern = ? OR domain_pattern = '*'
                ORDER BY CASE WHEN domain_pattern = ? THEN 0 ELSE 1 END
                LIMIT 1
                """,
                (domain, domain),
            ).fetchone()
            if not row:
                return FaultMode.NONE

            mode = FaultMode(row["mode"])
            remaining = int(row["remaining_hits"])
            if remaining == 1:
                conn.execute(
                    "DELETE FROM fault_rules WHERE domain_pattern = ?",
                    (row["domain_pattern"],),
                )
            elif remaining > 1:
                conn.execute(
                    "UPDATE fault_rules SET remaining_hits = remaining_hits - 1 WHERE domain_pattern = ?",
                    (row["domain_pattern"],),
                )
            return mode

    async def fetch(self, url: str) -> FetchResult:
        parsed = urlparse(url)
        domain = (parsed.hostname or "").lower()

        if not self.allow_private_network and _is_private_or_loopback_host(domain):
            raise FetchError(
                f"Blocked private/loopback host '{domain}' (SSRF guard)",
                error_code="SSRF_BLOCKED",
                retryable=False,
            )

        fault = self._consume_fault_rule(domain)
        if fault == FaultMode.HTTP_429:
            raise FetchError(
                f"Simulated upstream 429 Too Many Requests for {domain}",
                error_code="HTTP_429",
                retryable=True,
            )
        if fault == FaultMode.HTTP_500:
            raise FetchError(
                f"Simulated upstream 500 Internal Server Error for {domain}",
                error_code="HTTP_500",
                retryable=True,
            )
        if fault == FaultMode.TIMEOUT:
            await asyncio.sleep(0.05)
            raise FetchError(
                f"Simulated read timeout after {self.timeout_sec}s for {domain}",
                error_code="TIMEOUT",
                retryable=True,
            )
        if fault == FaultMode.LINK_ROT_404:
            raise FetchError(
                f"Simulated 404 Not Found (link rot) for {url}",
                error_code="HTTP_404",
                retryable=False,
            )
        if fault == FaultMode.CORRUPT_BODY:
            return FetchResult(
                url=url,
                content_type="text/html",
                body=b"<html><body>ok</body></html>",
                status_code=200,
            )

        headers = {
            "User-Agent": "RecallGridBot/1.0 (+https://github.com/recallgrid; local-knowledge-archiver)",
            "Accept": "text/html,application/xhtml+xml,text/plain,text/markdown,application/pdf;q=0.9,*/*;q=0.8",
        }
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_sec,
                follow_redirects=True,
                transport=self.transport,
            ) as client:
                response = await client.get(url, headers=headers)
        except httpx.TimeoutException as exc:
            raise FetchError(f"Request timed out: {exc}", error_code="TIMEOUT", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"Network error: {exc}", error_code="NETWORK_ERROR", retryable=True) from exc

        status = response.status_code
        if status == 429:
            raise FetchError(
                f"Upstream rate-limited (429) for {domain}",
                error_code="HTTP_429",
                retryable=True,
            )
        if status >= 500:
            raise FetchError(
                f"Upstream server error ({status}) for {domain}",
                error_code=f"HTTP_{status}",
                retryable=True,
            )
        if status >= 400:
            raise FetchError(
                f"Permanent client error ({status}) for {url}",
                error_code=f"HTTP_{status}",
                retryable=False,
            )

        body = response.content
        if len(body) > self.max_bytes:
            raise FetchError(
                f"Payload exceeded {self.max_bytes} byte limit",
                error_code="TOO_LARGE",
                retryable=False,
            )

        content_type = response.headers.get("content-type", "text/html").split(";")[0].strip().lower()
        return FetchResult(
            url=str(response.url),
            content_type=content_type,
            body=body,
            status_code=status,
        )
