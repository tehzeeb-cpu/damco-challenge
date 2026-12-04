export type SourceType = "url" | "pdf" | "markdown" | "note";

export type JobState =
  | "PENDING"
  | "FETCHING"
  | "EXTRACTING"
  | "INDEXING"
  | "READY"
  | "RETRY_SCHEDULED"
  | "DEAD_LETTER"
  | "DEDUPED";

export type BreakerState = "CLOSED" | "OPEN" | "HALF_OPEN";

export type FaultMode =
  | "NONE"
  | "HTTP_429"
  | "HTTP_500"
  | "TIMEOUT"
  | "LINK_ROT_404"
  | "CORRUPT_BODY";

export interface Job {
  id: string;
  source_type: SourceType;
  raw_source: string;
  canonical_url: string | null;
  domain: string | null;
  state: JobState;
  attempt_count: number;
  max_attempts: number;
  next_run_at: number;
  last_error: string | null;
  error_code: string | null;
  document_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentSummary {
  id: string;
  source_type: SourceType;
  raw_source: string;
  canonical_url: string | null;
  domain: string | null;
  title: string;
  summary: string;
  word_count: number;
  tags: string[];
  created_at: string;
  updated_at: string;
}

export interface DocumentDetail extends DocumentSummary {
  content: string;
  content_hash: string;
}

export interface SearchHit {
  document: DocumentSummary;
  rrf_score: number;
  bm25_rank: number | null;
  semantic_rank: number | null;
  semantic_similarity: number;
  snippet: string;
}

export interface SearchResponse {
  query: string;
  total_documents: number;
  hits: SearchHit[];
  answer: string | null;
  citations: Array<{
    index: string;
    document_id: string;
    title: string;
    source: string;
  }>;
  synthesis_mode: string;
  latency_ms: number;
}

export interface DomainHealth {
  domain: string;
  breaker_state: BreakerState;
  failure_count: number;
  opened_at: number | null;
  last_error: string | null;
  total_requests: number;
  total_failures: number;
}

export interface FaultRule {
  domain_pattern: string;
  mode: FaultMode;
  remaining_hits: number;
}

export interface SystemStats {
  total_documents: number;
  jobs_by_state: Record<string, number>;
  open_breakers: number;
  active_fault_rules: number;
  worker_running: boolean;
  metadata: Record<string, unknown>;
}
