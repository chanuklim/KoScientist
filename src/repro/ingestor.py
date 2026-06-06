from __future__ import annotations

import base64
from pathlib import Path

import pymupdf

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
        texts: list[str] = []
        images: list[str] = []
        for i, page in enumerate(doc):
            if i >= max_pages:
                break
            texts.append(page.get_text())
            png = page.get_pixmap(dpi=dpi).tobytes("png")
            images.append(base64.b64encode(png).decode("ascii"))
    finally:
        doc.close()

    full_text = "\n\n".join(texts)
    user_parts: list[dict] = [{"type": "text", "text": INGEST_INSTRUCTIONS + "\n\nEXTRACTED TEXT:\n" + full_text}]
    for page_num, b64 in enumerate(images, start=1):
        user_parts.append({"type": "text", "text": f"--- Page {page_num} ---"})  # anchor image to its page
        user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})

    paper = complete_model(llm, INGEST_SYSTEM, user_parts, PaperDoc)
    resolved_id = paper_id or pdf_path.stem
    return paper.model_copy(update={"paper_id": resolved_id})
