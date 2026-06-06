import json

import pymupdf

from repro.cli import main
from repro.llm import FakeClient
from repro.schemas import PaperDoc, ReproductionRecipe


def _make_pdf(path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "threshold 0.5")
    doc.save(str(path))
    doc.close()


def _paperdoc_json():
    return json.dumps({"paper_id": "x", "title": "T", "sections": {}, "equations": [], "tables": [], "figures": []})


def _recipe_json():
    return json.dumps({
        "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
        "target_claims": [{"key": "threshold", "value": 0.5, "tolerance": {"type": "rel", "value": 0.05}}],
        "assumptions": [], "confidence": {"governing_model": "high"},
    })


def test_ingest_writes_paperdoc(tmp_path, capsys):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf)
    out = tmp_path / "paperdoc.json"
    rc = main(["ingest", "--pdf", str(pdf), "--out", str(out), "--paper-id", "seed1"],
              llm=FakeClient([_paperdoc_json()]))
    assert rc == 0
    saved = PaperDoc.model_validate_json(out.read_text())
    assert saved.paper_id == "seed1"


def test_extract_recipe_writes_recipe_and_prints_review_notice(tmp_path, capsys):
    paper = tmp_path / "paperdoc.json"
    paper.write_text(_paperdoc_json())
    out = tmp_path / "recipe.json"
    rc = main(["extract-recipe", "--paper", str(paper), "--out", str(out)],
              llm=FakeClient([_recipe_json()]))
    assert rc == 0
    saved = ReproductionRecipe.model_validate_json(out.read_text())
    assert saved.target_claims[0].key == "threshold"
    assert "review" in capsys.readouterr().out.lower()


def test_extract_recipe_missing_input_returns_exit_2(tmp_path, capsys):
    rc = main(["extract-recipe", "--paper", str(tmp_path / "nope.json"), "--out", str(tmp_path / "r.json")],
              llm=FakeClient([_recipe_json()]))
    assert rc == 2
    assert "not found" in capsys.readouterr().err


def test_ingest_missing_pdf_returns_exit_2(tmp_path, capsys):
    out = tmp_path / "paperdoc.json"
    rc = main(["ingest", "--pdf", str(tmp_path / "nope.pdf"), "--out", str(out)],
              llm=FakeClient([_paperdoc_json()]))
    assert rc == 2
    assert "not found" in capsys.readouterr().err


def test_ingest_non_pdf_file_returns_exit_2(tmp_path, capsys):
    bad = tmp_path / "not_a.pdf"
    bad.write_text("this is plain text, not a PDF")
    out = tmp_path / "paperdoc.json"
    rc = main(["ingest", "--pdf", str(bad), "--out", str(out)],
              llm=FakeClient([_paperdoc_json()]))
    assert rc == 2
    assert "could not read PDF" in capsys.readouterr().err


def test_ingest_invalid_model_output_returns_exit_2(tmp_path, capsys):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf)
    out = tmp_path / "paperdoc.json"
    # PaperDoc requires paper_id; "{}" fails validation. Two failures (initial + retry).
    rc = main(["ingest", "--pdf", str(pdf), "--out", str(out)],
              llm=FakeClient(["{}", "{}"]))
    assert rc == 2
    assert "valid PaperDoc" in capsys.readouterr().err


def test_extract_recipe_invalid_model_output_returns_exit_2(tmp_path, capsys):
    paper = tmp_path / "paperdoc.json"
    paper.write_text(_paperdoc_json())
    out = tmp_path / "recipe.json"
    # ReproductionRecipe requires governing_model/numerical_method. Two failures.
    rc = main(["extract-recipe", "--paper", str(paper), "--out", str(out)],
              llm=FakeClient(["{}", "{}"]))
    assert rc == 2
    assert "valid ReproductionRecipe" in capsys.readouterr().err


def test_ingest_creates_missing_output_parent_dir(tmp_path):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf)
    out = tmp_path / "nested" / "deeper" / "paperdoc.json"  # parent dirs do not exist
    rc = main(["ingest", "--pdf", str(pdf), "--out", str(out)],
              llm=FakeClient([_paperdoc_json()]))
    assert rc == 0
    assert out.exists()  # parents were created, no traceback
