from repro.schemas import Figure, PaperDoc


def test_figure_drops_non_numeric_extracted_values():
    f = Figure.model_validate({
        "id": "fig2",
        "caption": "c",
        "extracted_values": {
            "good": 0.5,
            "stringy": "1.25",
            "null": None,
            "list": [0.1, 0.5],
            "text": "exponential",
            "flag": True,
        },
    })
    assert f.extracted_values == {"good": 0.5, "stringy": 1.25}


def test_figure_non_dict_extracted_values_becomes_empty():
    assert Figure.model_validate({"id": "f", "extracted_values": [1, 2]}).extracted_values == {}


def test_paperdoc_with_junk_figure_values_still_validates():
    doc = PaperDoc.model_validate({
        "paper_id": "p",
        "figures": [{"id": "f1", "caption": "", "extracted_values": {"d": None, "q": [0.1]}}],
    })
    assert doc.figures[0].extracted_values == {}
