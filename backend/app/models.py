from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class SourceType(str, Enum):
    URL = "url"
    PDF = "pdf"
    MARKDOWN = "markdown"
    NOTE = "note"


class JobState(str, Enum):
    PENDING = "PENDING"
    FETCHING = "FETCHING"
    EXTRACTING = "EXTRACTING"
    INDEXING = "INDEXING"
    READY = "READY"
    RETRY_SCHEDULED = "RETRY_SCHEDULED"
    DEAD_LETTER = "DEAD_LETTER"
    DEDUPED = "DEDUPED"


class BreakerState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class FaultMode(str, Enum):
    NONE = "NONE"
    HTTP_429 = "HTTP_429"
    HTTP_500 = "HTTP_500"
    TIMEOUT = "TIMEOUT"
    LINK_ROT_404 = "LINK_ROT_404"
    CORRUPT_BODY = "CORRUPT_BODY"


class IngestUrlsRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=50)
    tags: list[str] = Field(default_factory=list)


class IngestNoteRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1, max_length=100_000)
    source_url: str | None = None
    tags: list[str] = Field(default_factory=list)


class JobResponse(BaseModel):
    id: str
    source_type: SourceType
    raw_source: str
    canonical_url: str | None = None
    domain: str | None = None
    state: JobState
    attempt_count: int
    max_attempts: int
    next_run_at: float
    last_error: str | None = None
    error_code: str | None = None
    document_id: str | None = None
    created_at: str
    updated_at: str


class DocumentSummary(BaseModel):
    id: str
    source_type: SourceType
    raw_source: str
    canonical_url: str | None = None
    domain: str | None = None
    title: str
    summary: str
    word_count: int
    tags: list[str]
    created_at: str
    updated_at: str


class DocumentDetail(DocumentSummary):
    content: str
    content_hash: str


class SearchHit(BaseModel):
    document: DocumentSummary
    rrf_score: float
    bm25_rank: int | None = None
    semantic_rank: int | None = None
    semantic_similarity: float
    snippet: str


class SearchResponse(BaseModel):
    query: str
    total_documents: int
    hits: list[SearchHit]
    answer: str | None = None
    citations: list[dict[str, str]] = Field(default_factory=list)
    synthesis_mode: str = "extractive"
    latency_ms: float


class DomainHealthResponse(BaseModel):
    domain: str
    breaker_state: BreakerState
    failure_count: int
    opened_at: float | None = None
    last_error: str | None = None
    total_requests: int
    total_failures: int


class FaultRuleRequest(BaseModel):
    domain_pattern: str = Field(..., min_length=1, max_length=120)
    mode: FaultMode
    remaining_hits: int = Field(default=-1, ge=-1, le=100)


class FaultRuleResponse(BaseModel):
    domain_pattern: str
    mode: FaultMode
    remaining_hits: int


class SystemStatsResponse(BaseModel):
    total_documents: int
    jobs_by_state: dict[str, int]
    open_breakers: int
    active_fault_rules: int
    worker_running: bool
    metadata: dict[str, Any] = Field(default_factory=dict)
