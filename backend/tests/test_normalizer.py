import pytest

from app.ingestion.normalizer import canonicalize_url, compute_content_hash


def test_canonicalize_strips_tracking_params_and_fragments():
    url1, domain1 = canonicalize_url(
        "HTTPS://Docs.Python.Org:443/3/library/asyncio.html/?utm_source=hn&utm_medium=web&b=2&a=1#coroutines"
    )
    url2, domain2 = canonicalize_url(
        "https://docs.python.org/3/library/asyncio.html?a=1&b=2&fbclid=xyz"
    )
    assert url1 == url2 == "https://docs.python.org/3/library/asyncio.html?a=1&b=2"
    assert domain1 == domain2 == "docs.python.org"


def test_canonicalize_rejects_non_http_schemes():
    with pytest.raises(ValueError, match="Unsupported URL scheme"):
        canonicalize_url("file:///etc/passwd")
    with pytest.raises(ValueError, match="empty"):
        canonicalize_url("   ")


def test_content_hash_is_whitespace_and_case_invariant():
    h1 = compute_content_hash("Hello   World\n\nSystem Design")
    h2 = compute_content_hash("  hello world system   design ")
    assert h1 == h2
