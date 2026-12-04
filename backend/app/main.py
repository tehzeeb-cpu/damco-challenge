from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import httpx

from app.api.routes import router
from app.config import Settings, settings as default_settings
from app.db import Database
from app.ingestion.fetcher import ResilientFetcher
from app.queue.worker import IngestionWorkerPool
from app.resilience.circuit_breaker import CircuitBreakerManager
from app.resilience.rate_limiter import DomainRateLimiter
from app.search.hybrid import HybridSearchEngine


def create_app(
    app_settings: Settings | None = None,
    *,
    start_worker: bool = True,
    init_schema_now: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    cfg = app_settings or default_settings
    db = Database(cfg.db_path)
    if init_schema_now:
        db.init_schema()

    rate_limiter = DomainRateLimiter(
        capacity=cfg.rate_limit_capacity,
        refill_per_sec=cfg.rate_limit_refill_per_sec,
    )
    circuit_breaker = CircuitBreakerManager(
        db=db,
        failure_threshold=cfg.circuit_failure_threshold,
        reset_timeout_sec=cfg.circuit_reset_timeout_sec,
    )
    fetcher = ResilientFetcher(
        db=db,
        timeout_sec=cfg.fetch_timeout_sec,
        max_bytes=cfg.max_fetch_bytes,
        allow_private_network=cfg.allow_private_network_fetch,
        transport=transport,
    )
    worker = IngestionWorkerPool(
        db=db,
        settings=cfg,
        fetcher=fetcher,
        rate_limiter=rate_limiter,
        circuit_breaker=circuit_breaker,
    )
    search_engine = HybridSearchEngine(db=db)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        db.init_schema()
        if start_worker:
            worker.start()
        try:
            yield
        finally:
            await worker.stop()

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description="Local-first asynchronous knowledge & tab ingestion system with resilient retries, circuit breaking, deduplication, and hybrid RRF search.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.settings = cfg
    app.state.db = db
    app.state.rate_limiter = rate_limiter
    app.state.circuit_breaker = circuit_breaker
    app.state.fetcher = fetcher
    app.state.worker = worker
    app.state.search_engine = search_engine

    app.include_router(router)
    return app


app = create_app(init_schema_now=False)
