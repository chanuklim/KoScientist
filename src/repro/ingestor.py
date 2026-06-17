from __future__ import annotations

import base64
from pathlib import Path

import pymupdf
import pymupdf4llm

from .llm import LLMClient, complete_model
from .schemas import PaperDoc

INGEST_SYSTEM = (
    "You convert a scientific paper into a structured PaperDoc JSON object. "
    "You are given the extracted text and one image per page. Recover governing "
    "equations as LaTeX (use the page images, which render math the text loses). "
    "Reply with a single JSON object and nothing else."
)

INGEST_INSTRUCTIONS = (
    "Produce a JSON object with these keys: "
    "paper_id (string, may be empty), title (string), sections (object of "
    "section-name -> text), equations (array of {id, latex, context}; context is "
    "the surrounding sentence or label identifying the equation), tables "
    "(array of {id, caption, rows}), figures (array of {id, caption, "
    "extracted_values}). extracted_values is an object of named numeric readings "
    "you can confidently read from a figure (else an empty object). Prefer numbers "
    "stated in text/tables; figure readings are best-effort. Output JSON only."
)

MAX_PAGES = 20


def _markdown_pages(doc: "pymupdf.Document", n_pages: int) -> list[str]:
    """Per-page Markdown via pymupdf4llm: preserves reading order (multi-column)
    and table structure, which plain get_text() loses. Returns one string per
    page (index-aligned to pages 0..n_pages-1)."""
    chunks = pymupdf4llm.to_markdown(
        doc, pages=list(range(n_pages)), page_chunks=True, show_progress=False
    )
    pages = [""] * n_pages
    for pos, ch in enumerate(chunks):
        text = ch.get("text", "") or ""
        # metadata.page_number is 1-based; fall back to arrival position if absent
        pn = ch.get("metadata", {}).get("page_number")
        i = (pn - 1) if isinstance(pn, int) else pos
        if 0 <= i < n_pages:
            pages[i] = text
    return pages


def ingest_pdf(
    pdf_path,
    llm: LLMClient,
    *,
    paper_id: str | None = None,
    max_pages: int = MAX_PAGES,
    dpi: int = 150,
) -> PaperDoc:
    """Extract a PaperDoc from a paper PDF (hybrid: text + per-page images).

    Raises FileNotFoundError if pdf_path does not exist (a plain builtin, so
    callers can catch it uniformly; pymupdf's own error is a RuntimeError subclass).

    Each page is rendered to a PNG at `dpi` and sent as an image alongside the
    extracted text. Total request size grows with page count x dpi; for very long
    or figure-dense papers, lower `dpi` or `max_pages` to stay within the model's
    context/token budget.
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(str(pdf_path))

    doc = pymupdf.open(str(pdf_path))
    try:
        n_pages = min(doc.page_count, max_pages)
        # Structured Markdown channel (reading order + tables). Per page, fall back
        # to sorted plain text if Markdown came back empty (e.g. image-only page).
        md_pages = _markdown_pages(doc, n_pages)
        texts: list[str] = []
        images: list[str] = []
        for i in range(n_pages):
            page = doc[i]
            text = md_pages[i] if md_pages[i].strip() else page.get_text(sort=True)
            texts.append(text)
            png = page.get_pixmap(dpi=dpi).tobytes("png")
            images.append(base64.b64encode(png).decode("ascii"))
    finally:
        doc.close()

    full_text = "\n\n".join(texts)
    user_parts: list[dict] = [{"type": "text", "text": INGEST_INSTRUCTIONS + "\n\nEXTRACTED TEXT:\n" + full_text}]
    for page_num, b64 in enumerate(images, start=1):
        user_parts.append({"type": "text", "text": f"--- Page {page_num} ---"})  # anchor image to its page
        user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})

    # temperature=0: principled deterministic-intent default for extraction (does not
    # fully determinize gpt-5.4-mini — see the note in recipe_extractor.extract_recipe)
    paper = complete_model(llm, INGEST_SYSTEM, user_parts, PaperDoc, temperature=0.0)
    resolved_id = paper_id or pdf_path.stem
    # keep the raw extracted text so claim source_quotes can be grounded against
    # what the paper actually says (not the model's lossy section summaries)
    return paper.model_copy(update={"paper_id": resolved_id, "source_text": full_text})
