from dataclasses import dataclass
from io import BytesIO
import re
from bs4 import BeautifulSoup
from pypdf import PdfReader

from app.ingestion.normalizer import normalize_whitespace


@dataclass
class ExtractedContent:
    title: str
    content: str
    summary: str
    word_count: int


def build_summary(text: str, max_chars: int = 320) -> str:
    """Create a concise extractive summary from leading sentences."""
    if not text:
        return ""
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) <= max_chars:
        return flat
    sentences = re.split(r"(?<=[.!?])\s+", flat)
    selected: list[str] = []
    total = 0
    for sentence in sentences:
        if total + len(sentence) + 1 > max_chars and selected:
            break
        selected.append(sentence)
        total += len(sentence) + 1
        if total >= max_chars * 0.75:
            break
    summary = " ".join(selected).strip()
    if len(summary) > max_chars:
        summary = summary[: max_chars - 3].rstrip() + "..."
    return summary


def extract_html(html_bytes: bytes, fallback_title: str) -> ExtractedContent:
    """Strip boilerplate tags (nav, footer, scripts) and extract main readable text."""
    text_html = html_bytes.decode("utf-8", errors="replace")
    soup = BeautifulSoup(text_html, "html.parser")

    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = h1.get_text(" ", strip=True)
    if not title:
        title = fallback_title

    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "aside", "iframe"]):
        tag.decompose()

    main_node = soup.find("main") or soup.find("article") or soup.body or soup
    raw_text = main_node.get_text("\n", strip=True)
    cleaned = normalize_whitespace(raw_text)
    if len(cleaned) < 20:
        raise ValueError("Extracted HTML content is too short or empty")

    return ExtractedContent(
        title=title[:200],
        content=cleaned,
        summary=build_summary(cleaned),
        word_count=len(cleaned.split()),
    )


def extract_pdf(pdf_bytes: bytes, fallback_title: str) -> ExtractedContent:
    """Extract text page-by-page from an uploaded PDF document."""
    reader = PdfReader(BytesIO(pdf_bytes))
    pages: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        extracted = page.extract_text() or ""
        if extracted.strip():
            pages.append(f"[Page {idx}]\n{extracted.strip()}")

    cleaned = normalize_whitespace("\n\n".join(pages))
    if not cleaned:
        raise ValueError("PDF contains no extractable text (possibly scanned image)")

    meta_title = ""
    if reader.metadata and getattr(reader.metadata, "title", None):
        meta_title = str(reader.metadata.title).strip()

    title = (meta_title or fallback_title)[:200]
    return ExtractedContent(
        title=title,
        content=cleaned,
        summary=build_summary(cleaned),
        word_count=len(cleaned.split()),
    )


def extract_plain_or_markdown(raw_text: str, fallback_title: str) -> ExtractedContent:
    """Extract title (from first markdown H1 if present) and normalized text."""
    cleaned = normalize_whitespace(raw_text)
    if not cleaned:
        raise ValueError("Document body cannot be empty")

    title = fallback_title
    first_line = cleaned.splitlines()[0].strip()
    if first_line.startswith("#"):
        heading = first_line.lstrip("#").strip()
        if heading:
            title = heading

    return ExtractedContent(
        title=title[:200],
        content=cleaned,
        summary=build_summary(cleaned),
        word_count=len(cleaned.split()),
    )
