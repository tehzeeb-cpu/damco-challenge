import pytest

from app.main import create_app
from app.search.synthesizer import synthesize_answer
from tests.conftest import make_mock_transport


@pytest.mark.asyncio
async def test_hybrid_search_rrf_and_special_character_resilience(temp_settings):
    app = create_app(temp_settings, start_worker=False, transport=make_mock_transport())
    worker = app.state.worker

    worker.enqueue_note(
        title="Handling HTTP_429 Rate Limits in Python Async Workers",
        content=(
            "When an external API returns HTTP_429, use a per-domain token bucket and "
            "exponential backoff with jitter so workers do not amplify retry storms."
        ),
        tags=["resilience", "python"],
    )
    worker.enqueue_note(
        title="SQLite FTS5 Porter Tokenizer Tuning",
        content=(
            "SQLite WAL mode combined with FTS5 porter stemming enables sub-10ms "
            "full-text lexical search without running a separate Elasticsearch cluster."
        ),
        tags=["sqlite", "search"],
    )
    await worker.process_until_idle()

    engine = app.state.search_engine
    hits, total, latency = engine.search("HTTP_429: (rate-limit) /backoff?", limit=5)
    assert total == 2
    assert latency >= 0.0
    assert len(hits) >= 1
    assert "HTTP_429" in hits[0].document.title

    # Tag filter narrows results cleanly
    sqlite_hits, _, _ = engine.search("search", tag="sqlite")
    assert len(sqlite_hits) == 1
    assert "SQLite" in sqlite_hits[0].document.title

    answer, citations, mode = await synthesize_answer(
        "How should workers handle HTTP_429?", hits, temp_settings
    )
    assert mode == "extractive"
    assert "[1]" in answer
    assert len(citations) >= 1
