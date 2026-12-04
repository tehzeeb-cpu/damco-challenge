import { useState } from "react";
import { Flame, Trash2, Zap } from "lucide-react";
import { api } from "../api/client";
import type { FaultMode, FaultRule } from "../types";

interface Props {
  faults: FaultRule[];
  onRefresh: () => void;
  onMessage: (msg: string) => void;
  onError: (msg: string) => void;
}

const MODES: Array<{ value: FaultMode; label: string; behavior: string }> = [
  { value: "HTTP_429", label: "HTTP 429 Rate Limit", behavior: "Retryable • Backoff + Trips Breaker" },
  { value: "HTTP_500", label: "HTTP 500 Server Error", behavior: "Retryable • Exponential Backoff -> DLQ" },
  { value: "TIMEOUT", label: "Upstream Timeout", behavior: "Retryable • Triggers Circuit Breaker" },
  { value: "LINK_ROT_404", label: "HTTP 404 Link Rot", behavior: "Permanent • Straight to DLQ (No Wasted Retries)" },
  { value: "CORRUPT_BODY", label: "Empty / Corrupt HTML", behavior: "Permanent • Extraction Guard -> DLQ" },
];

export function ChaosPanel({ faults, onRefresh, onMessage, onError }: Props) {
  const [domainPattern, setDomainPattern] = useState("httpbin.org");
  const [mode, setMode] = useState<FaultMode>("HTTP_429");
  const [hits, setHits] = useState<number>(3);
  const [testUrl, setTestUrl] = useState("https://httpbin.org/html");

  const handleSaveFault = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api.upsertFaultRule({
        domain_pattern: domainPattern,
        mode,
        remaining_hits: hits,
      });
      onMessage(`Active fault rule set: ${mode} on "${domainPattern}" (${hits === -1 ? "persistent" : `${hits} hits`}).`);
      onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to save fault rule");
    }
  };

  const handleDeleteFault = async (pattern: string) => {
    try {
      await api.deleteFaultRule(pattern);
      onMessage(`Removed fault rule for "${pattern}".`);
      onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to delete fault rule");
    }
  };

  const handleRunChaosDemo = async () => {
    try {
      await api.upsertFaultRule({
        domain_pattern: "httpbin.org",
        mode,
        remaining_hits: hits,
      });
      await api.ingestUrls([testUrl], ["chaos-demo"]);
      onMessage(`Injected ${mode} and queued ${testUrl}. Check Pipeline & Health tab!`);
      onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Chaos test failed");
    }
  };

  return (
    <div className="grid-2">
      <form className="panel" onSubmit={handleSaveFault}>
        <h2 className="section-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <Flame size={18} color="#f59e0b" /> Failure-Mode Simulator (Live Demo Tool)
        </h2>
        <p className="section-sub">
          Inject deterministic network failures to demonstrate exponential backoff, circuit breaking, and Dead-Letter Queue isolation during demos.
        </p>

        <div className="field">
          <label>Domain Pattern (exact hostname or * for all)</label>
          <input
            type="text"
            className="mono"
            value={domainPattern}
            onChange={(e) => setDomainPattern(e.target.value)}
          />
        </div>

        <div className="field">
          <label>Failure Mode</label>
          <select value={mode} onChange={(e) => setMode(e.target.value as FaultMode)}>
            {MODES.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label} — {m.behavior}
              </option>
            ))}
          </select>
        </div>

        <div className="field">
          <label>Remaining Hits (-1 = persistent until cleared)</label>
          <input
            type="number"
            min={-1}
            max={100}
            value={hits}
            onChange={(e) => setHits(Number(e.target.value))}
          />
        </div>

        <div className="field">
          <label>Quick-Probe URL (for 1-click inject + enqueue)</label>
          <input
            type="text"
            className="mono"
            value={testUrl}
            onChange={(e) => setTestUrl(e.target.value)}
          />
        </div>

        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <button type="submit" className="btn btn-secondary">
            Save Fault Rule
          </button>
          <button type="button" className="btn btn-primary" onClick={handleRunChaosDemo}>
            <Zap size={15} /> Inject & Queue Probe URL
          </button>
        </div>
      </form>

      <div className="panel">
        <h2 className="section-title">Active Fault Rules ({faults.length})</h2>
        <p className="section-sub">
          Rules intercept outbound fetches before hitting the network, letting you test edge cases safely offline.
        </p>

        {faults.length === 0 ? (
          <p style={{ color: "#8b96ab", margin: 0 }}>No active fault rules. All fetches run normally.</p>
        ) : (
          <div className="card-list">
            {faults.map((f) => (
              <div
                key={f.domain_pattern}
                className="item-card"
                style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}
              >
                <div>
                  <div className="mono" style={{ fontWeight: 600 }}>{f.domain_pattern}</div>
                  <div className="mono" style={{ fontSize: "0.76rem", color: "#f59e0b", marginTop: 2 }}>
                    {f.mode} • {f.remaining_hits === -1 ? "Persistent" : `${f.remaining_hits} hit(s) left`}
                  </div>
                </div>
                <button className="btn btn-danger btn-sm" onClick={() => handleDeleteFault(f.domain_pattern)}>
                  <Trash2 size={14} /> Clear
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
