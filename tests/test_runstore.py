from repro.runstore import RunStore
from repro.schemas import Verdict, ClaimVerdict


def test_save_then_load_roundtrip(tmp_path):
    store = RunStore(tmp_path)
    verdict = Verdict(
        per_claim=[ClaimVerdict(key="k", target=1.0, produced=1.0, passed=True, error_margin=0.0)],
        score=1.0,
        status="reproduced",
        report="1/1",
    )
    store.save("run42", "verdict", verdict)
    loaded = store.load("run42", "verdict", Verdict)
    assert loaded == verdict
    assert (tmp_path / "run42" / "verdict.json").exists()


def test_run_dir_is_created(tmp_path):
    store = RunStore(tmp_path)
    d = store.run_dir("abc")
    assert d.exists()
    assert d.name == "abc"
