import { RefreshCw, RotateCcw, ShieldAlert } from "lucide-react";
import { api } from "../api/client";
import type { DomainHealth, Job, JobState } from "../types";

interface Props {
  jobs: Job[];
  domains: DomainHealth[];
  onRefresh: () => void;
  onMessage: (msg: string) => void;
  onError: (msg: string) => void;
}

const STATE_BADGE: Record<JobState, string> = {
  READY: "badge-green",
  DEDUPED: "badge-purple",
  PENDING: "badge-blue",
  FETCHING: "badge-blue",
  EXTRACTING: "badge-blue",
  INDEXING: "badge-blue",
  RETRY_SCHEDULED: "badge-amber",
  DEAD_LETTER: "badge-red",
};

export function QueueMonitor({ jobs, domains, onRefresh, onMessage, onError }: Props) {
  const dlqCount = jobs.filter((j) => j.state === "DEAD_LETTER").length;

  const handleRetryOne = async (jobId: string) => {
    try {
      await api.retryJob(jobId);
      onMessage("Re-queued job and reset domain circuit breaker.");
      onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Retry failed");
    }
  };

  const handleRetryAll = async () => {
    try {
      const res = await api.retryAllDlq();
      onMessage(`Re-queued ${res.requeued} Dead-Letter job(s).`);
      onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "DLQ replay failed");
    }
  };

  const handleResetBreaker = async (domain: string) => {
    try {
      await api.resetDomainBreaker(domain);
      onMessage(`Reset circuit breaker for ${domain} to CLOSED.`);
      onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Reset failed");
    }
  };

  return (
    <div className="card-list">
      <div className="panel">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
          <div>
            <h2 className="section-title" style={{ marginBottom: 2 }}>
              Per-Domain Circuit Breakers & Health
            </h2>
            <p className="section-sub" style={{ marginBottom: 0 }}>
              Tracks upstream failures per domain (<span className="mono">CLOSED → OPEN → HALF_OPEN</span>) to prevent retry storms.
            </p>
          </div>
          <button className="btn btn-secondary btn-sm" onClick={onRefresh}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>

        {domains.length === 0 ? (
          <p style={{ color: "#8b96ab", margin: 0 }}>No external domains fetched yet.</p>
        ) : (
          <div className="card-list">
            {domains.map((d) => (
              <div key={d.domain} className="item-card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                <div>
                  <div className="mono" style={{ fontWeight: 600 }}>{d.domain}</div>
                  <div className="mono" style={{ fontSize: "0.75rem", color: "#8b96ab", marginTop: 2 }}>
                    requests: {d.total_requests} • failures: {d.total_failures} • streak: {d.failure_count}
                  </div>
                  {d.last_error && (
                    <div style={{ fontSize: "0.78rem", color: "#f87171", marginTop: 4 }}>{d.last_error}</div>
                  )}
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span
                    className={`badge mono ${
                      d.breaker_state === "CLOSED"
                        ? "badge-green"
                        : d.breaker_state === "OPEN"
                        ? "badge-red"
                        : "badge-amber"
                    }`}
                  >
                    {d.breaker_state}
                  </span>
                  {d.breaker_state !== "CLOSED" && (
                    <button className="btn btn-secondary btn-sm" onClick={() => handleResetBreaker(d.domain)}>
                      Reset Breaker
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="panel">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
          <div>
            <h2 className="section-title" style={{ marginBottom: 2 }}>
              Ingestion Job Queue & Dead-Letter Queue ({jobs.length})
            </h2>
            <p className="section-sub" style={{ marginBottom: 0 }}>
              Real-time state machine backed by SQLite WAL leases and exponential backoff.
            </p>
          </div>
          {dlqCount > 0 && (
            <button className="btn btn-danger btn-sm" onClick={handleRetryAll}>
              <RotateCcw size={14} /> Replay All DLQ ({dlqCount})
            </button>
          )}
        </div>

        {jobs.length === 0 ? (
          <p style={{ color: "#8b96ab", margin: 0 }}>No jobs recorded yet.</p>
        ) : (
          <div className="card-list">
            {jobs.map((job) => (
              <div key={job.id} className="item-card">
                <div className="item-card-header">
                  <div>
                    <div className="mono" style={{ fontSize: "0.86rem", fontWeight: 600 }}>
                      [{job.source_type.toUpperCase()}] {job.raw_source}
                    </div>
                    <div className="mono" style={{ fontSize: "0.73rem", color: "#8b96ab", marginTop: 3 }}>
                      attempts: {job.attempt_count}/{job.max_attempts}
                      {job.canonical_url ? ` • canonical: ${job.canonical_url}` : ""}
                    </div>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <span className={`badge mono ${STATE_BADGE[job.state]}`}>{job.state}</span>
                    {(job.state === "DEAD_LETTER" || job.state === "RETRY_SCHEDULED") && (
                      <button className="btn btn-secondary btn-sm" onClick={() => handleRetryOne(job.id)}>
                        <RotateCcw size={13} /> Retry Now
                      </button>
                    )}
                  </div>
                </div>
                {job.last_error && (
                  <div
                    className="mono"
                    style={{
                      marginTop: 8,
                      fontSize: "0.76rem",
                      color: job.state === "DEDUPED" ? "#c084fc" : "#fca5a5",
                      display: "flex",
                      alignItems: "center",
                      gap: 6,
                    }}
                  >
                    <ShieldAlert size={13} />
                    {job.error_code ? `[${job.error_code}] ` : ""}
                    {job.last_error}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
