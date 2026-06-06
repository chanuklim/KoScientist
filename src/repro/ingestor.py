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
    "section-name -> text), equations (array of {id, latex, context}), tables "
    "(array of {id, caption, rows}), figures (array of {id, caption, "
    "extracted_values}). extracted_values is an object of named numeric readings "
    "you can confidently read from a figure (else an empty object). Prefer numbers "
    "stated in text/tables; figure readings are best-effort. Output JSON only."
)

MAX_PAGES = 20


def ingest_pdf(pdf_path, llm: LLMClient, *, paper_id: str | None = None, max_pages: int = MAX_PAGES) -> PaperDoc:
    pdf_path = Path(pdf_path)
    doc = pymupdf.open(str(pdf_path))
    try:
        texts: list[str] = []
        images: list[str] = []
        for i, page in enumerate(doc):
            if i >= max_pages:
                break
            texts.append(page.get_text())
            png = page.get_pixmap(dpi=150).tobytes("png")
            images.append(base64.b64encode(png).decode("ascii"))
    finally:
        doc.close()

    full_text = "\n\n".join(texts)
    user_parts: list[dict] = [{"type": "text", "text": INGEST_INSTRUCTIONS + "\n\nEXTRACTED TEXT:\n" + full_text}]
    for b64 in images:
        user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})

    paper = complete_model(llm, INGEST_SYSTEM, user_parts, PaperDoc)
    resolved_id = paper_id or pdf_path.stem
    return paper.model_copy(update={"paper_id": resolved_id})
