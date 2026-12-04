import { useState } from "react";
import { BookOpen, Search, Trash2, X } from "lucide-react";
import { api } from "../api/client";
import type { DocumentDetail, DocumentSummary, SearchResponse } from "../types";

interface Props {
  documents: DocumentSummary[];
  onRefresh: () => void;
  onError: (msg: string) => void;
}

export function SearchVault({ documents, onRefresh, onError }: Props) {
  const [query, setQuery] = useState("");
  const [selectedTag, setSelectedTag] = useState<string>("");
  const [searchResult, setSearchResult] = useState<SearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [activeDoc, setActiveDoc] = useState<DocumentDetail | null>(null);

  const allTags = Array.from(
    new Set(documents.flatMap((d) => d.tags))
  ).sort();

  const runSearch = async (qOverride?: string, tagOverride?: string) => {
    const q = (qOverride ?? query).trim();
    if (!q) {
      setSearchResult(null);
      return;
    }
    setSearching(true);
    try {
      const res = await api.search(q, (tagOverride ?? selectedTag) || undefined);
      setSearchResult(res);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Search failed");
    } finally {
      setSearching(false);
    }
  };

  const openDocument = async (docId: string) => {
    try {
      const detail = await api.getDocument(docId);
      setActiveDoc(detail);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Could not load document");
    }
  };

  const handleDelete = async (docId: string) => {
    try {
      await api.deleteDocument(docId);
      if (activeDoc?.id === docId) setActiveDoc(null);
      onRefresh();
      if (query.trim()) await runSearch();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Delete failed");
    }
  };

  const filteredDocs = selectedTag
    ? documents.filter((d) => d.tags.includes(selectedTag))
    : documents;

  return (
    <div className="card-list">
      <form
        className="panel"
        onSubmit={(e) => {
          e.preventDefault();
          runSearch();
        }}
      >
        <h2 className="section-title">Hybrid Vault Search (BM25 + Semantic RRF)</h2>
        <p className="section-sub">
          Fuses SQLite FTS5 exact lexical matches with TF-IDF semantic similarity via Reciprocal Rank Fusion (<span className="mono">k=60</span>).
        </p>

        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <input
            type="text"
            style={{ flex: "1 1 320px" }}
            placeholder='Try "HTTP_429 backoff", "PgBouncer pooling", or "retry storms"...'
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button type="submit" className="btn btn-primary" disabled={searching || !query.trim()}>
            <Search size={16} />
            {searching ? "Searching..." : "Search"}
          </button>
          {searchResult && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setQuery("");
                setSearchResult(null);
              }}
            >
              Clear
            </button>
          )}
        </div>

        {allTags.length > 0 && (
          <div className="tag-row" style={{ marginTop: 12 }}>
            <span
              className="tag-chip"
              style={selectedTag === "" ? { borderColor: "#50fc7b", color: "#50fc7b" } : undefined}
              onClick={() => {
                setSelectedTag("");
                if (query.trim()) runSearch(query, "");
              }}
            >
              All ({documents.length})
            </span>
            {allTags.map((t) => (
              <span
                key={t}
                className="tag-chip"
                style={selectedTag === t ? { borderColor: "#50fc7b", color: "#50fc7b" } : undefined}
                onClick={() => {
                  const next = selectedTag === t ? "" : t;
                  setSelectedTag(next);
                  if (query.trim()) runSearch(query, next);
                }}
              >
                #{t}
              </span>
            ))}
          </div>
        )}
      </form>

      {searchResult && (
        <div className="panel">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 className="section-title" style={{ margin: 0 }}>
              Results ({searchResult.hits.length})
            </h3>
            <span className="mono" style={{ fontSize: "0.78rem", color: "#8b96ab" }}>
              {searchResult.latency_ms} ms • mode: {searchResult.synthesis_mode}
            </span>
          </div>

          {searchResult.answer && (
            <div className="answer-box">
              <div style={{ fontSize: "0.75rem", fontWeight: 700, color: "#50fc7b", marginBottom: 6 }}>
                CITED SYNTHESIS
              </div>
              <p style={{ margin: "0 0 10px", fontSize: "0.92rem" }}>{searchResult.answer}</p>
              {searchResult.citations.length > 0 && (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {searchResult.citations.map((c) => (
                    <button
                      key={c.document_id}
                      type="button"
                      className="tag-chip"
                      onClick={() => openDocument(c.document_id)}
                    >
                      [{c.index}] {c.title}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {searchResult.hits.length === 0 ? (
            <p style={{ color: "#8b96ab", margin: 0 }}>No matching documents found.</p>
          ) : (
            <div className="card-list">
              {searchResult.hits.map((hit) => (
                <div key={hit.document.id} className="item-card">
                  <div className="item-card-header">
                    <div>
                      <button
                        type="button"
                        onClick={() => openDocument(hit.document.id)}
                        style={{
                          background: "none",
                          border: "none",
                          color: "#e8edf5",
                          padding: 0,
                          fontSize: "0.98rem",
                          fontWeight: 600,
                          cursor: "pointer",
                          textAlign: "left",
                        }}
                      >
                        {hit.document.title}
                      </button>
                      <div className="mono" style={{ fontSize: "0.74rem", color: "#8b96ab", marginTop: 2 }}>
                        {hit.document.canonical_url || hit.document.raw_source}
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", justifyContent: "flex-end" }}>
                      <span className="badge badge-green mono">RRF {hit.rrf_score.toFixed(4)}</span>
                      {hit.bm25_rank && (
                        <span className="badge badge-blue mono">BM25 #{hit.bm25_rank}</span>
                      )}
                      {hit.semantic_rank && (
                        <span className="badge badge-purple mono">
                          Sem #{hit.semantic_rank} ({hit.semantic_similarity.toFixed(2)})
                        </span>
                      )}
                    </div>
                  </div>
                  <p style={{ margin: "8px 0 0", fontSize: "0.86rem", color: "#c2cad8" }}>
                    {hit.snippet}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="panel">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <h3 className="section-title" style={{ margin: 0 }}>
            Archived Knowledge Vault ({filteredDocs.length})
          </h3>
        </div>

        {filteredDocs.length === 0 ? (
          <p style={{ color: "#8b96ab", margin: 0 }}>
            Vault is empty. Head to <strong>Capture</strong> and click <strong>Load Offline Engineering Vault</strong> or paste URLs.
          </p>
        ) : (
          <div className="card-list">
            {filteredDocs.map((doc) => (
              <div key={doc.id} className="item-card">
                <div className="item-card-header">
                  <div>
                    <div style={{ fontWeight: 600, fontSize: "0.95rem" }}>{doc.title}</div>
                    <div className="mono" style={{ fontSize: "0.74rem", color: "#8b96ab", marginTop: 2 }}>
                      {doc.source_type.toUpperCase()} • {doc.word_count} words • {doc.canonical_url || doc.raw_source}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 6 }}>
                    <button className="btn btn-secondary btn-sm" onClick={() => openDocument(doc.id)}>
                      <BookOpen size={14} /> Read
                    </button>
                    <button className="btn btn-danger btn-sm" onClick={() => handleDelete(doc.id)}>
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
                <p style={{ margin: "8px 0 0", fontSize: "0.84rem", color: "#9aa5b8" }}>{doc.summary}</p>
                {doc.tags.length > 0 && (
                  <div className="tag-row">
                    {doc.tags.map((t) => (
                      <span key={t} className="tag-chip" onClick={() => setSelectedTag(t)}>
                        #{t}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {activeDoc && (
        <div className="drawer-backdrop" onClick={() => setActiveDoc(null)}>
          <div className="drawer-panel" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
              <div>
                <h2 style={{ margin: 0, fontSize: "1.15rem" }}>{activeDoc.title}</h2>
                <div className="mono" style={{ fontSize: "0.74rem", color: "#8b96ab", marginTop: 4 }}>
                  {activeDoc.canonical_url || activeDoc.raw_source}
                </div>
              </div>
              <button className="btn btn-secondary btn-sm" onClick={() => setActiveDoc(null)}>
                <X size={16} />
              </button>
            </div>

            <div className="mono" style={{ fontSize: "0.72rem", color: "#50fc7b", margin: "12px 0" }}>
              SHA-256: {activeDoc.content_hash}
            </div>

            <pre
              style={{
                whiteSpace: "pre-wrap",
                fontFamily: "inherit",
                fontSize: "0.9rem",
                lineHeight: 1.65,
                background: "#090b0f",
                padding: 16,
                borderRadius: 10,
                border: "1px solid #252c3b",
              }}
            >
              {activeDoc.content}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
