import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "source",
    "si",
    "yclid",
    "igshid",
}


def canonicalize_url(raw_url: str) -> tuple[str, str]:
    """
    Normalize a URL for deterministic deduplication and extract its domain.

    - Enforces http/https scheme
    - Lowercases scheme and hostname
    - Removes default ports (:80, :443) and URL fragments (#section)
    - Strips known tracking query params (utm_*, fbclid, gclid, etc.)
    - Sorts remaining query params and strips trailing slash (except root '/')
    """
    candidate = raw_url.strip()
    if not candidate:
        raise ValueError("URL cannot be empty")
    if "://" not in candidate:
        candidate = f"https://{candidate}"

    parsed = urlparse(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme: {scheme}")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ValueError(f"Invalid URL host: {raw_url}")

    port = parsed.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443) or port is None:
        netloc = hostname
    else:
        netloc = f"{hostname}:{port}"

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    filtered_params.sort(key=lambda pair: (pair[0], pair[1]))
    query = urlencode(filtered_params)

    canonical = urlunparse((scheme, netloc, path, "", query, ""))
    return canonical, hostname


def normalize_whitespace(text: str) -> str:
    """Collapse erratic whitespace while preserving paragraph breaks."""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    return cleaned.strip()


def compute_content_hash(text: str) -> str:
    """Compute SHA-256 over whitespace-normalized, lowercased content for deduplication."""
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
