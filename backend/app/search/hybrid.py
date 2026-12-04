from collections import Counter
import json
import math
import re
import time

from app.db import Database
from app.models import DocumentSummary, SearchHit, SourceType

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "has", "have", "in", "into", "is", "it", "its", "of", "on", "or", "that",
    "the", "their", "this", "to", "was", "were", "will", "with", "what", "how",
    "why", "when", "where", "which", "who", "can", "could", "should", "would",
}


def tokenize(text: str) -> list[str]:
    """Extract lowercase alphanumeric/underscore tokens, filtering trivial stopwords."""
    tokens = re.findall(r"[a-z0-9_]{2,}", text.lower())
    return [tok for tok in tokens if tok not in STOPWORDS]


def compute_tf_vector(title: str, content: str, tags: list[str]) -> dict[str, float]:
    """
    Build a sublinear TF vector with title and tag weighting.
    Stored as JSON per document so semantic scoring runs without heavy ML wheels.
    """
    counts: Counter[str] = Counter()
    for tok in tokenize(content):
        counts[tok] += 1.0
    for tok in tokenize(title):
        counts[tok] += 2.5
    for tok in tokenize(" ".join(tags)):
        counts[tok] += 2.0

    if not counts:
        return {}

    weighted = {term: 1.0 + math.log(freq) for term, freq in counts.items()}
    norm = math.sqrt(sum(v * v for v in weighted.values()))
    if norm == 0.0:
        return {}
    return {term: round(val / norm, 5) for term, val in weighted.items()}


def _safe_fts_query(query: str) -> str:
    """
    Convert arbitrary user input (e.g. error stack traces, URLs) into a safe FTS5 query.
    Prevents FTS5 syntax crashes on characters like '-', ':', '/', '(', ')'.
    """
    tokens = re.findall(r"[a-zA-Z0-9_]+", query)
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens[:16])


def extract_snippet(content: str, query_tokens: list[str], window: int = 240) -> str:
    """Locate the highest-density passage for the query and return a clean excerpt."""
    if not content:
        return ""
    flat = re.sub(r"\s+", " ", content).strip()
    if len(flat) <= window:
        return flat

    lowered = flat.lower()
    best_pos = 0
    best_score = -1

    # Probe positions around token hits to find the richest snippet.
    candidate_positions = [0]
    for tok in query_tokens[:6]:
        pos = lowered.find(tok)
        if pos != -1:
            candidate_positions.append(max(0, pos - 60))

    for pos in candidate_positions:
        chunk = lowered[pos : pos + window]
        score = sum(1 for tok in query_tokens if tok in chunk)
        if score > best_score:
            best_score = score
            best_pos = pos

    snippet = flat[best_pos : best_pos + window].strip()
    if best_pos > 0:
        snippet = "..." + snippet
    if best_pos + window < len(flat):
        snippet = snippet + "..."
    return snippet


class HybridSearchEngine:
    """
    Combines exact lexical BM25 (SQLite FTS5) with TF-IDF semantic cosine similarity
    via Reciprocal Rank Fusion (RRF, k=60).
    """

    def __init__(self, db: Database, rrf_k: int = 60) -> None:
        self.db = db
        self.rrf_k = rrf_k

    def search(self, query: str, limit: int = 10, tag: str | None = None) -> tuple[list[SearchHit], int, float]:
        t0 = time.perf_counter()
        query_tokens = tokenize(query)

        with self.db.connection() as conn:
            docs_rows = conn.execute(
                "SELECT * FROM documents ORDER BY created_at DESC"
            ).fetchall()

            total_docs = len(docs_rows)
            if total_docs == 0 or not query.strip():
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return [], total_docs, round(elapsed_ms, 2)

            docs_by_id = {row["id"]: row for row in docs_rows}

            if tag:
                tag_lower = tag.strip().lower()
                docs_by_id = {
                    doc_id: row
                    for doc_id, row in docs_by_id.items()
                    if any(t.lower() == tag_lower for t in json.loads(row["tags_json"]))
                }

            if not docs_by_id:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return [], total_docs, round(elapsed_ms, 2)

            # 1) Lexical BM25 via SQLite FTS5
            bm25_ranks: dict[str, int] = {}
            fts_q = _safe_fts_query(query)
            if fts_q:
                fts_rows = conn.execute(
                    """
                    SELECT doc_id, bm25(documents_fts, 3.0, 1.0, 2.0) AS score
                    FROM documents_fts
                    WHERE documents_fts MATCH ?
                    ORDER BY score ASC
                    LIMIT 50
                    """,
                    (fts_q,),
                ).fetchall()
                rank_idx = 1
                for row in fts_rows:
                    doc_id = row["doc_id"]
                    if doc_id in docs_by_id:
                        bm25_ranks[doc_id] = rank_idx
                        rank_idx += 1

            # 2) Semantic TF-IDF cosine similarity
            doc_vectors: dict[str, dict[str, float]] = {}
            df_counts: Counter[str] = Counter()
            for doc_id, row in docs_by_id.items():
                vec = json.loads(row["tfidf_json"] or "{}")
                doc_vectors[doc_id] = vec
                for term in vec:
                    df_counts[term] += 1

            n_docs = max(1, len(docs_by_id))
            query_tf = Counter(query_tokens)
            query_vec: dict[str, float] = {}
            for term, freq in query_tf.items():
                idf = math.log((n_docs + 1) / (df_counts.get(term, 0) + 1)) + 1.0
                query_vec[term] = (1.0 + math.log(freq)) * idf
            q_norm = math.sqrt(sum(v * v for v in query_vec.values())) or 1.0
            query_vec = {k: v / q_norm for k, v in query_vec.items()}

            semantic_scores: dict[str, float] = {}
            for doc_id, dvec in doc_vectors.items():
                dot = sum(q_val * dvec.get(term, 0.0) for term, q_val in query_vec.items())
                if dot > 0.0:
                    semantic_scores[doc_id] = dot

            sorted_sem = sorted(semantic_scores.items(), key=lambda x: x[1], reverse=True)
            semantic_ranks = {doc_id: idx for idx, (doc_id, _) in enumerate(sorted_sem, start=1)}

            # 3) Reciprocal Rank Fusion
            candidate_ids = set(bm25_ranks.keys()) | set(semantic_ranks.keys())
            scored_candidates: list[tuple[str, float]] = []
            for doc_id in candidate_ids:
                score = 0.0
                if doc_id in bm25_ranks:
                    score += 1.0 / (self.rrf_k + bm25_ranks[doc_id])
                if doc_id in semantic_ranks:
                    score += 1.0 / (self.rrf_k + semantic_ranks[doc_id])
                scored_candidates.append((doc_id, score))

            scored_candidates.sort(key=lambda item: item[1], reverse=True)

            hits: list[SearchHit] = []
            for doc_id, rrf_score in scored_candidates[:limit]:
                row = docs_by_id[doc_id]
                summary = DocumentSummary(
                    id=row["id"],
                    source_type=SourceType(row["source_type"]),
                    raw_source=row["raw_source"],
                    canonical_url=row["canonical_url"],
                    domain=row["domain"],
                    title=row["title"],
                    summary=row["summary"],
                    word_count=row["word_count"],
                    tags=json.loads(row["tags_json"]),
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                hits.append(
                    SearchHit(
                        document=summary,
                        rrf_score=round(rrf_score, 6),
                        bm25_rank=bm25_ranks.get(doc_id),
                        semantic_rank=semantic_ranks.get(doc_id),
                        semantic_similarity=round(semantic_scores.get(doc_id, 0.0), 4),
                        snippet=extract_snippet(row["content"], query_tokens),
                    )
                )

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return hits, total_docs, round(elapsed_ms, 2)
