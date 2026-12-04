import { useRef, useState } from "react";
import { FileUp, Link2, Sparkles, StickyNote } from "lucide-react";
import { api } from "../api/client";

interface Props {
  onIngested: (message: string) => void;
  onError: (message: string) => void;
}

export function CapturePanel({ onIngested, onError }: Props) {
  const [urlsText, setUrlsText] = useState("");
  const [urlTags, setUrlTags] = useState("reading-list, engineering");
  const [noteTitle, setNoteTitle] = useState("");
  const [noteUrl, setNoteUrl] = useState("");
  const [noteContent, setNoteContent] = useState("");
  const [noteTags, setNoteTags] = useState("notes");
  const [fileTags, setFileTags] = useState("docs");
  const [busy, setBusy] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const parseTags = (raw: string) =>
    raw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

  const handleBatchUrls = async (e: React.FormEvent) => {
    e.preventDefault();
    const urls = urlsText
      .split(/\r?\n/)
      .map((u) => u.trim())
      .filter(Boolean);
    if (urls.length === 0) return;

    setBusy(true);
    try {
      const jobs = await api.ingestUrls(urls, parseTags(urlTags));
      setUrlsText("");
      const deduped = jobs.filter((j) => j.state === "DEDUPED").length;
      onIngested(
        `Queued ${jobs.length} URL(s)${deduped ? ` (${deduped} deduplicated immediately)` : ""}.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to queue URLs");
    } finally {
      setBusy(false);
    }
  };

  const handleNoteSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!noteTitle.trim() || !noteContent.trim()) return;

    setBusy(true);
    try {
      await api.ingestNote({
        title: noteTitle,
        content: noteContent,
        source_url: noteUrl.trim() || undefined,
        tags: parseTags(noteTags),
      });
      setNoteTitle("");
      setNoteUrl("");
      setNoteContent("");
      onIngested("Note queued for extraction & hybrid indexing.");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to ingest note");
    } finally {
      setBusy(false);
    }
  };

  const handleFileChange = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    try {
      await api.ingestFile(file, parseTags(fileTags));
      onIngested(`Uploaded "${file.name}" into ingestion pipeline.`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "File upload failed");
    } finally {
      setBusy(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleSeedDemo = async () => {
    setBusy(true);
    try {
      const jobs = await api.seedDemo();
      onIngested(`Loaded ${jobs.length} curated engineering notes into your vault.`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load demo data");
    } finally {
      setBusy(false);
    }
  };

  const fillSampleTabDump = () => {
    setUrlsText(
      [
        "https://docs.python.org/3/library/asyncio-task.html?utm_source=hn",
        "https://docs.python.org/3/library/asyncio-task.html#coroutines",
        "https://httpbin.org/html",
        "https://httpbin.org/status/404",
      ].join("\n")
    );
  };

  return (
    <div className="card-list">
      <div className="panel" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 className="section-title">Quick Demo Seed</h2>
          <p className="section-sub" style={{ marginBottom: 0 }}>
            Populate 6 real systems-engineering notes offline to test Hybrid BM25 + Semantic RRF search immediately.
          </p>
        </div>
        <button className="btn btn-primary" disabled={busy} onClick={handleSeedDemo}>
          <Sparkles size={16} />
          Load Offline Engineering Vault
        </button>
      </div>

      <div className="grid-2">
        <form className="panel" onSubmit={handleBatchUrls}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
            <h2 className="section-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Link2 size={18} color="#50fc7b" /> Batch Tab / URL Dump
            </h2>
            <button type="button" className="btn btn-secondary btn-sm" onClick={fillSampleTabDump}>
              Insert Sample Tabs
            </button>
          </div>
          <p className="section-sub">
            Paste one URL per line. Tracking params (<span className="mono">utm_*</span>, fragments) are canonicalized & deduplicated automatically.
          </p>

          <div className="field">
            <label>URLs (one per line)</label>
            <textarea
              className="mono"
              placeholder={"https://example.com/article?utm_source=twitter\nhttps://example.com/article#top"}
              value={urlsText}
              onChange={(e) => setUrlsText(e.target.value)}
            />
          </div>

          <div className="field">
            <label>Tags (comma-separated)</label>
            <input
              type="text"
              value={urlTags}
              onChange={(e) => setUrlTags(e.target.value)}
            />
          </div>

          <button type="submit" className="btn btn-primary" disabled={busy || !urlsText.trim()}>
            Queue URLs for Async Fetch
          </button>
        </form>

        <form className="panel" onSubmit={handleNoteSubmit}>
          <h2 className="section-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <StickyNote size={18} color="#60a5fa" /> Quick Snippet / Research Note
          </h2>
          <p className="section-sub">
            Save debugging insights, architecture snippets, or copied highlights directly into the searchable index.
          </p>

          <div className="field">
            <label>Title</label>
            <input
              type="text"
              placeholder="e.g. Why SQLite FTS5 beat Elasticsearch for local tools"
              value={noteTitle}
              onChange={(e) => setNoteTitle(e.target.value)}
            />
          </div>

          <div className="field">
            <label>Optional Reference URL</label>
            <input
              type="text"
              placeholder="https://..."
              value={noteUrl}
              onChange={(e) => setNoteUrl(e.target.value)}
            />
          </div>

          <div className="field">
            <label>Content / Markdown</label>
            <textarea
              placeholder="Paste error traces, key takeaways, or design notes..."
              value={noteContent}
              onChange={(e) => setNoteContent(e.target.value)}
            />
          </div>

          <div className="field">
            <label>Tags (comma-separated)</label>
            <input
              type="text"
              value={noteTags}
              onChange={(e) => setNoteTags(e.target.value)}
            />
          </div>

          <button
            type="submit"
            className="btn btn-primary"
            disabled={busy || !noteTitle.trim() || !noteContent.trim()}
          >
            Save & Index Note
          </button>
        </form>
      </div>

      <div className="panel">
        <h2 className="section-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <FileUp size={18} color="#c084fc" /> Upload PDF, Markdown, or Text File
        </h2>
        <p className="section-sub">
          PDFs are extracted page-by-page; empty/scanned PDFs route cleanly to the Dead-Letter Queue with diagnostic error codes.
        </p>

        <div className="grid-2" style={{ alignItems: "center" }}>
          <div className="field" style={{ marginBottom: 0 }}>
            <label>Tags for uploaded file</label>
            <input
              type="text"
              value={fileTags}
              onChange={(e) => setFileTags(e.target.value)}
            />
          </div>

          <div
            className="dropzone"
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") fileInputRef.current?.click();
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.md,.txt"
              style={{ display: "none" }}
              onChange={(e) => handleFileChange(e.target.files?.[0])}
            />
            <strong>Click to upload .pdf, .md, or .txt</strong>
            <div style={{ fontSize: "0.78rem", color: "#8b96ab", marginTop: 4 }}>
              Max 2.5 MB • SHA-256 deduplicated
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
