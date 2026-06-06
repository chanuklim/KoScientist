import pytest

from repro.runstore import RunStore
from repro.schemas import Verdict, ClaimVerdict


def _verdict():
    return Verdict(
        per_claim=[ClaimVerdict(key="k", target=1.0, produced=1.0, passed=True, error_margin=0.0)],
        score=1.0,
        status="reproduced",
        report="1/1",
    )


def test_save_then_load_roundtrip(tmp_path):
    store = RunStore(tmp_path)
    verdict = _verdict()
    path = store.save("run42", "verdict", verdict)
    assert path == tmp_path / "run42" / "verdict.json"
    assert path.exists()
    loaded = store.load("run42", "verdict", Verdict)
    assert loaded == verdict


def test_run_dir_is_created(tmp_path):
    store = RunStore(tmp_path)
    d = store.run_dir("abc")
    assert d.exists()
    assert d.name == "abc"
    assert d.parent == tmp_path


def test_load_missing_run_fails_loudly(tmp_path):
    store = RunStore(tmp_path)
    with pytest.raises(FileNotFoundError):
        store.load("nope", "verdict", Verdict)
    # a failed load must not create the run directory as a side effect
    assert not (tmp_path / "nope").exists()
