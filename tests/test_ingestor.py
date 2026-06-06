import json

import pymupdf

from repro.ingestor import ingest_pdf
from repro.llm import FakeClient
from repro.schemas import PaperDoc


def _make_pdf(path, text="Critical threshold is 0.5 for the giant component."):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()


def _paperdoc_json():
    return json.dumps({
        "paper_id": "tmp",
        "title": "Percolation",
        "sections": {"results": "threshold 0.5"},
        "equations": [{"id": "eq1", "latex": "S = 1 - G_0(u)"}],
        "tables": [],
        "figures": [{"id": "f1", "caption": "giant component", "extracted_values": {"threshold": 0.5}}],
    })


def test_ingest_pdf_returns_validated_paperdoc(tmp_path):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf)
    fake = FakeClient([_paperdoc_json()])
    doc = ingest_pdf(pdf, fake, paper_id="seed1")
    assert isinstance(doc, PaperDoc)
    assert doc.paper_id == "seed1"  # paper_id argument overrides model output
    assert doc.equations[0].latex == "S = 1 - G_0(u)"


def test_ingest_pdf_passes_text_and_image_parts(tmp_path):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf, text="UNIQUE_MARKER_TEXT")
    fake = FakeClient([_paperdoc_json()])
    ingest_pdf(pdf, fake)
    system, parts = fake.calls[0]
    text_blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "UNIQUE_MARKER_TEXT" in text_blob  # extracted text reached the model
    assert any(p["type"] == "image_url" for p in parts)  # at least one page image


def test_ingest_pdf_defaults_paper_id_to_filename_stem(tmp_path):
    pdf = tmp_path / "myfile.pdf"
    _make_pdf(pdf)
    fake = FakeClient([_paperdoc_json()])
    doc = ingest_pdf(pdf, fake)
    assert doc.paper_id == "myfile"
