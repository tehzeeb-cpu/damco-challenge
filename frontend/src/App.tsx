import { useCallback, useEffect, useState } from "react";
import { Activity, Database, Flame, Layers, PlusCircle, Search } from "lucide-react";
import { api } from "./api/client";
import { CapturePanel } from "./components/CapturePanel";
import { ChaosPanel } from "./components/ChaosPanel";
import { QueueMonitor } from "./components/QueueMonitor";
import { SearchVault } from "./components/SearchVault";
import type { DocumentSummary, DomainHealth, FaultRule, Job, SystemStats } from "./types";

type TabId = "search" | "capture" | "pipeline" | "chaos";

export function App() {
  const [tab, setTab] = useState<TabId>("search");
  const [stats, setStats] = useState<SystemStats | null>(null);
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [domains, setDomains] = useState<DomainHealth[]>([]);
  const [faults, setFaults] = useState<FaultRule[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [s, d, j, dh, f] = await Promise.all([
        api.getStats(),
        api.listDocuments(),
        api.listJobs(),
        api.listDomainHealth(),
        api.listFaultRules(),
      ]);
      setStats(s);
      setDocuments(d);
      setJobs(j);
      setDomains(dh);
      setFaults(f);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Backend unreachable");
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    const es = new EventSource("/api/events");
    const onUpdate = () => {
      refreshAll();
    };
    es.addEventListener("job_updated", onUpdate);
    es.addEventListener("document_indexed", onUpdate);
    es.addEventListener("dlq_requeued", onUpdate);
    return () => {
      es.close();
    };
  }, [refreshAll]);

  const showNotice = (msg: string) => {
    setErrorMsg(null);
    setNotice(msg);
    refreshAll();
  };

  const showError = (msg: string) => {
    setNotice(null);
    setErrorMsg(msg);
  };

  const dlqCount = stats?.jobs_by_state["DEAD_LETTER"] ?? 0;
  const activeCount =
    (stats?.jobs_by_state["PENDING"] ?? 0) +
    (stats?.jobs_by_state["FETCHING"] ?? 0) +
    (stats?.jobs_by_state["EXTRACTING"] ?? 0) +
    (stats?.jobs_by_state["INDEXING"] ?? 0) +
    (stats?.jobs_by_state["RETRY_SCHEDULED"] ?? 0);

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-icon">
            <Layers size={20} />
          </div>
          <div>
            <h1>RecallGrid</h1>
            <p>Async Knowledge &amp; Tab Tamer • Resilient Ingestion + Hybrid RRF Search</p>
          </div>
        </div>

        <div className="stats-strip">
          <div className="stat-pill">
            <Database size={14} color="#50fc7b" />
            <span>Docs:</span>
            <strong>{stats?.total_documents ?? 0}</strong>
          </div>
          <div className="stat-pill">
            <Activity size={14} color="#60a5fa" />
            <span>In-Flight:</span>
            <strong>{activeCount}</strong>
          </div>
          <div className="stat-pill">
            <span>DLQ:</span>
            <strong style={{ color: dlqCount > 0 ? "#f87171" : "#e8edf5" }}>{dlqCount}</strong>
          </div>
          <div className="stat-pill">
            <span>Open Breakers:</span>
            <strong style={{ color: (stats?.open_breakers ?? 0) > 0 ? "#f59e0b" : "#e8edf5" }}>
              {stats?.open_breakers ?? 0}
            </strong>
          </div>
        </div>
      </header>

      {notice && <div className="alert-banner alert-ok">{notice}</div>}
      {errorMsg && <div className="alert-banner alert-err">{errorMsg}</div>}

      <nav className="tabs-bar">
        <button
          className={`tab-btn ${tab === "search" ? "active" : ""}`}
          onClick={() => setTab("search")}
        >
          <Search size={16} /> Search &amp; Vault ({documents.length})
        </button>
        <button
          className={`tab-btn ${tab === "capture" ? "active" : ""}`}
          onClick={() => setTab("capture")}
        >
          <PlusCircle size={16} /> Capture Tabs / PDFs / Notes
        </button>
        <button
          className={`tab-btn ${tab === "pipeline" ? "active" : ""}`}
          onClick={() => setTab("pipeline")}
        >
          <Activity size={16} /> Pipeline &amp; Health ({jobs.length})
        </button>
        <button
          className={`tab-btn ${tab === "chaos" ? "active" : ""}`}
          onClick={() => setTab("chaos")}
        >
          <Flame size={16} /> Failure Simulator ({faults.length})
        </button>
      </nav>

      <main>
        {tab === "search" && (
          <SearchVault documents={documents} onRefresh={refreshAll} onError={showError} />
        )}
        {tab === "capture" && (
          <CapturePanel onIngested={showNotice} onError={showError} />
        )}
        {tab === "pipeline" && (
          <QueueMonitor
            jobs={jobs}
            domains={domains}
            onRefresh={refreshAll}
            onMessage={showNotice}
            onError={showError}
          />
        )}
        {tab === "chaos" && (
          <ChaosPanel
            faults={faults}
            onRefresh={refreshAll}
            onMessage={showNotice}
            onError={showError}
          />
        )}
      </main>
    </div>
  );
}

export default App;
