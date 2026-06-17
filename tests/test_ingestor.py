import json

import pymupdf
import pytest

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


def test_ingest_pdf_missing_file_raises_builtin_filenotfound(tmp_path):
    fake = FakeClient([_paperdoc_json()])
    with pytest.raises(FileNotFoundError):  # plain builtin, so the CLI can catch it
        ingest_pdf(tmp_path / "nope.pdf", fake)


def test_ingest_pdf_caps_image_count_at_max_pages(tmp_path):
    pdf = tmp_path / "multi.pdf"
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page().insert_text((72, 72), "page text")
    doc.save(str(pdf))
    doc.close()
    fake = FakeClient([_paperdoc_json()])
    ingest_pdf(pdf, fake, max_pages=2)
    _, parts = fake.calls[0]
    assert sum(1 for p in parts if p["type"] == "image_url") == 2  # capped at max_pages


def test_ingest_pdf_uses_markdown_tables(tmp_path):
    # a table's cell values should survive into the text channel as markdown
    import pymupdf
    pdf = tmp_path / "tbl.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    # draw a simple 2x2 grid with text so pymupdf4llm detects a table
    page.insert_text((72, 72), "Results table follows.")
    page.draw_line((60, 100), (300, 100)); page.draw_line((60, 140), (300, 140))
    page.draw_line((60, 100), (60, 140)); page.draw_line((180, 100), (180, 140)); page.draw_line((300, 100), (300, 140))
    page.insert_text((70, 125), "threshold"); page.insert_text((190, 125), "0.5927")
    doc.save(str(pdf)); doc.close()
    fake = FakeClient([_paperdoc_json()])
    ingest_pdf(pdf, fake)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "0.5927" in blob  # the cell value reached the model


def test_ingest_pdf_fallback_when_markdown_empty(tmp_path, monkeypatch):
    # if pymupdf4llm yields no text for a page, fall back to get_text(sort=True)
    import repro.ingestor as ing
    pdf = tmp_path / "p.pdf"
    _make_pdf(pdf, text="FALLBACK_MARKER")
    monkeypatch.setattr(ing, "_markdown_pages", lambda doc, n: [""])  # force empty markdown
    fake = FakeClient([_paperdoc_json()])
    ingest_pdf(pdf, fake)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "FALLBACK_MARKER" in blob


def test_ingest_pdf_sets_source_text_to_extracted_text(tmp_path):
    pdf = tmp_path / "p.pdf"
    _make_pdf(pdf, text="GROUNDING_SOURCE_MARKER 0.5927")
    fake = FakeClient([_paperdoc_json()])
    doc = ingest_pdf(pdf, fake)
    assert "GROUNDING_SOURCE_MARKER 0.5927" in doc.source_text  # raw extracted text retained


def test_ingest_pdf_uses_temperature_zero(tmp_path):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf)
    fake = FakeClient([_paperdoc_json()])
    ingest_pdf(pdf, fake, paper_id="seed1")
    assert fake.temperatures == [0.0]
