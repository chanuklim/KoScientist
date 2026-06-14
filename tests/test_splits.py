import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from repro.splits import (
    PaperEntry,
    SplitFile,
    load_split,
    make_split,
    manifest_sha256,
    paper_key,
    select_papers,
)

IDS = [f"id/{i:03d}" for i in range(100)]


def _manifest(tmp_path: Path, ids=None) -> Path:
    ids = IDS if ids is None else ids
    entries = [
        {"arxiv_id": i, "title": f"paper {i}", "filename": f"{i.replace('/', '_')}.pdf"}
        for i in ids
    ]
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(entries))
    return path


def test_make_split_is_deterministic():
    a = make_split(IDS, seed=42)
    b = make_split(IDS, seed=42)
    assert a.dev == b.dev and a.test == b.test


def test_make_split_sizes_and_disjoint():
    s = make_split(IDS, seed=1, dev_size=70)
    assert len(s.dev) == 70 and len(s.test) == 30
    assert not set(s.dev) & set(s.test)
    assert sorted(s.dev + s.test) == sorted(IDS)


def test_make_split_input_order_does_not_matter():
    s1 = make_split(IDS, seed=7)
    s2 = make_split(list(reversed(IDS)), seed=7)
    assert s1.dev == s2.dev


def test_make_split_different_seed_differs():
    assert make_split(IDS, seed=1).dev != make_split(IDS, seed=2).dev


def test_make_split_lists_are_sorted_for_stable_diffs():
    s = make_split(IDS, seed=3)
    assert s.dev == sorted(s.dev) and s.test == sorted(s.test)


def test_make_split_rejects_duplicate_ids():
    with pytest.raises(ValueError):
        make_split(IDS + [IDS[0]], seed=1)


def test_splitfile_rejects_overlap_and_dupes():
    with pytest.raises(ValidationError):
        SplitFile(version=1, seed=1, manifest_sha256="", dev=["a", "b"], test=["b"])
    with pytest.raises(ValidationError):
        SplitFile(version=1, seed=1, manifest_sha256="", dev=["a", "a"], test=["b"])


def test_load_split_roundtrip(tmp_path):
    s = make_split(IDS, seed=5)
    p = tmp_path / "split.json"
    p.write_text(s.model_dump_json(indent=2))
    loaded = load_split(p)
    assert loaded == s


def test_paper_key_replaces_slash():
    assert paper_key("cond-mat/0008064") == "cond-mat_0008064"
    assert paper_key("1010.5829") == "1010.5829"


def test_select_papers_dev(tmp_path):
    manifest = _manifest(tmp_path)
    split = make_split(IDS, seed=1, manifest_sha=manifest_sha256(manifest))
    papers = select_papers(split, manifest, tmp_path, "dev")
    assert len(papers) == 70
    assert all(isinstance(p, PaperEntry) for p in papers)
    first = papers[0]
    assert first.paper_key == paper_key(first.arxiv_id)
    assert first.pdf_path.parent == tmp_path


def test_select_papers_guards_test_split(tmp_path):
    manifest = _manifest(tmp_path)
    split = make_split(IDS, seed=1, manifest_sha=manifest_sha256(manifest))
    with pytest.raises(PermissionError):
        select_papers(split, manifest, tmp_path, "test")
    papers = select_papers(split, manifest, tmp_path, "test", allow_test=True)
    assert len(papers) == 30


def test_select_papers_warns_on_manifest_hash_mismatch(tmp_path, capsys):
    manifest = _manifest(tmp_path)
    split = make_split(IDS, seed=1, manifest_sha="0" * 64)
    select_papers(split, manifest, tmp_path, "dev")
    assert "manifest" in capsys.readouterr().err.lower()


def test_select_papers_rejects_ids_missing_from_manifest(tmp_path):
    manifest = _manifest(tmp_path, ids=IDS[:50])  # half the split ids absent
    split = make_split(IDS, seed=1, manifest_sha=manifest_sha256(manifest))
    with pytest.raises(ValueError):
        select_papers(split, manifest, tmp_path, "dev")


def test_make_eval_split_all_dev_empty_test():
    from repro.splits import make_eval_split
    s = make_eval_split(["b/2", "a/1", "c/3"], manifest_sha="abc")
    assert s.test == []
    assert s.dev == sorted(s.dev)            # sorted for stable diffs
    assert "a/1" in s.dev and len(s.dev) == 3
    assert s.manifest_sha256 == "abc"


def test_make_eval_split_rejects_duplicates():
    import pytest
    from repro.splits import make_eval_split
    with pytest.raises(ValueError):
        make_eval_split(["a/1", "a/1"])
