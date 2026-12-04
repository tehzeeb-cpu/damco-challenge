import re
import httpx

from app.config import Settings
from app.models import SearchHit
from app.search.hybrid import tokenize


def _extractive_synthesis(query: str, hits: list[SearchHit]) -> tuple[str, list[dict[str, str]]]:
    """
    Build a deterministic, citation-grounded answer directly from the top retrieved hits.
    Works 100% offline with zero external LLM dependency.
    """
    if not hits:
        return "No matching documents found in your vault yet.", []

    q_tokens = set(tokenize(query))
    scored_sentences: list[tuple[float, int, str]] = []
    citations: list[dict[str, str]] = []

    for idx, hit in enumerate(hits[:4], start=1):
        citations.append(
            {
                "index": str(idx),
                "document_id": hit.document.id,
                "title": hit.document.title,
                "source": hit.document.canonical_url or hit.document.raw_source,
            }
        )
        candidate_text = f"{hit.snippet.replace('...', ' ')} {hit.document.summary}"
        sentences = re.split(r"(?<=[.!?])\s+", candidate_text.strip())
        for sent in sentences:
            cleaned = sent.strip()
            if len(cleaned) < 25:
                continue
            s_tokens = set(tokenize(cleaned))
            overlap = len(q_tokens & s_tokens)
            score = overlap * 2.0 + hit.rrf_score * 100.0
            scored_sentences.append((score, idx, cleaned))

    scored_sentences.sort(key=lambda item: item[0], reverse=True)
    seen: set[str] = set()
    selected_lines: list[str] = []
    for _, cite_idx, sent in scored_sentences:
        norm = sent.lower()
        if norm in seen:
            continue
        seen.add(norm)
        selected_lines.append(f"{sent} [{cite_idx}]")
        if len(selected_lines) >= 3:
            break

    if not selected_lines:
        lead = hits[0]
        selected_lines.append(f"{lead.document.summary} [1]")

    return " ".join(selected_lines), citations


async def synthesize_answer(
    query: str,
    hits: list[SearchHit],
    settings: Settings,
) -> tuple[str, list[dict[str, str]], str]:
    """
    Synthesize a cited answer from retrieved vault documents.
    Uses optional OpenAI-compatible LLM when configured, with automatic fallback to
    deterministic extractive synthesis on error or missing API key.
    """
    extractive_answer, citations = _extractive_synthesis(query, hits)
    if not hits or not settings.llm_api_key:
        return extractive_answer, citations, "extractive"

    context_blocks = []
    for idx, hit in enumerate(hits[:4], start=1):
        context_blocks.append(
            f"[{idx}] Title: {hit.document.title}\nExcerpt: {hit.snippet}\nSummary: {hit.document.summary}"
        )

    prompt = (
        "Answer the user's question using ONLY the numbered sources below. "
        "Cite sources inline as [1], [2], etc. Keep it concise (2-4 sentences).\n\n"
        f"Question: {query}\n\nSources:\n" + "\n\n".join(context_blocks)
    )

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                json={
                    "model": settings.llm_model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            text = data["choices"][0]["message"]["content"].strip()
            if text:
                return text, citations, "llm"
    except Exception:
        # Graceful degradation: never fail search because an external LLM timed out.
        return extractive_answer, citations, "extractive_fallback"

    return extractive_answer, citations, "extractive"
