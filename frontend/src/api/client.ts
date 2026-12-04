import type {
  DocumentDetail,
  DocumentSummary,
  DomainHealth,
  FaultMode,
  FaultRule,
  Job,
  SearchResponse,
  SystemStats,
} from "../types";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const text = await res.text();
    let msg = text;
    try {
      const parsed = JSON.parse(text);
      msg = parsed.detail || text;
    } catch {
      // plain text fallback
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getStats: () => requestJson<SystemStats>("/api/stats"),
  seedDemo: () =>
    requestJson<Job[]>("/api/demo/seed", { method: "POST" }),

  ingestUrls: (urls: string[], tags: string[]) =>
    requestJson<Job[]>("/api/ingest/urls", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls, tags }),
    }),

  ingestNote: (payload: {
    title: string;
    content: string;
    source_url?: string;
    tags: string[];
  }) =>
    requestJson<Job>("/api/ingest/note", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  ingestFile: (file: File, tags: string[]) => {
    const form = new FormData();
    form.append("file", file);
    form.append("tags", tags.join(","));
    return requestJson<Job>("/api/ingest/file", {
      method: "POST",
      body: form,
    });
  },

  listJobs: (state?: string) => {
    const qs = state ? `?state=${encodeURIComponent(state)}` : "";
    return requestJson<Job[]>(`/api/jobs${qs}`);
  },

  retryJob: (jobId: string) =>
    requestJson<Job>(`/api/jobs/${jobId}/retry`, { method: "POST" }),

  retryAllDlq: () =>
    requestJson<{ requeued: number }>("/api/jobs/retry-dlq", { method: "POST" }),

  listDocuments: (tag?: string) => {
    const qs = tag ? `?tag=${encodeURIComponent(tag)}` : "";
    return requestJson<DocumentSummary[]>(`/api/documents${qs}`);
  },

  getDocument: (docId: string) =>
    requestJson<DocumentDetail>(`/api/documents/${docId}`),

  deleteDocument: (docId: string) =>
    requestJson<{ deleted: string }>(`/api/documents/${docId}`, {
      method: "DELETE",
    }),

  search: (q: string, tag?: string) => {
    const params = new URLSearchParams({ q, limit: "10" });
    if (tag) params.set("tag", tag);
    return requestJson<SearchResponse>(`/api/search?${params.toString()}`);
  },

  listDomainHealth: () =>
    requestJson<DomainHealth[]>("/api/resilience/domains"),

  resetDomainBreaker: (domain: string) =>
    requestJson<{ domain: string; breaker_state: string }>(
      `/api/resilience/domains/${encodeURIComponent(domain)}/reset`,
      { method: "POST" }
    ),

  listFaultRules: () => requestJson<FaultRule[]>("/api/resilience/faults"),

  upsertFaultRule: (payload: {
    domain_pattern: string;
    mode: FaultMode;
    remaining_hits: number;
  }) =>
    requestJson<FaultRule>("/api/resilience/faults", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteFaultRule: (domainPattern: string) =>
    requestJson<{ deleted: string }>(
      `/api/resilience/faults/${encodeURIComponent(domainPattern)}`,
      { method: "DELETE" }
    ),
};
