import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "build_seed_testbed",
    Path(__file__).resolve().parent.parent / "scripts" / "build_seed_testbed.py",
)
bst = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bst)


def _cand(arxiv_id, title, year, citations):
    return {"arxiv_id": arxiv_id, "title": title, "year": year, "citations": citations,
            "authors": [], "matched_queries": ["q"]}


def test_date_filter_builds_openalex_range():
    assert bst._date_filter(2024, 2025) == "from_publication_date:2024-01-01,to_publication_date:2025-12-31"
    assert bst._date_filter(None, None) is None


def test_select_candidates_filters_offtopic_excluded_and_year():
    cands = {
        "a/1": _cand("a/1", "Percolation on complex networks", 2024, 5),
        "a/2": _cand("a/2", "Quantum error correction with qubits", 2025, 999),
        "a/3": _cand("a/3", "Epidemic spreading thresholds", 2025, 3),
        "a/4": _cand("a/4", "Network robustness under attack", 2023, 50),
        "a/5": _cand("a/5", "Cascading failures in networks", 2024, 1),
    }
    out = bst.select_candidates(cands, exclude_ids={"a/5"}, target=10, min_year=2024, max_year=2025)
    ids = [c["arxiv_id"] for c in out]
    assert "a/2" not in ids
    assert "a/4" not in ids
    assert "a/5" not in ids
    assert set(ids) == {"a/1", "a/3"}


def test_select_candidates_ranks_by_citations_and_caps_target():
    cands = {f"a/{i}": _cand(f"a/{i}", "percolation network", 2024, i) for i in range(10)}
    out = bst.select_candidates(cands, exclude_ids=set(), target=3, min_year=2024, max_year=2025)
    assert [c["arxiv_id"] for c in out] == ["a/9", "a/8", "a/7"]
    assert all("filename" in c for c in out)
