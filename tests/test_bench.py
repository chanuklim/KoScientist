import json

import pymupdf
import pytest

from repro.bench import BenchConfig, run_bench, run_paper
from repro.llm import FakeClient
from repro.schemas import ExecutionResult, PaperDoc, ReproduceResult
from repro.splits import PaperEntry

PAPERDOC = json.dumps(
    {"paper_id": "p", "title": "T", "sections": {"intro": "text"},
     "source_text": "The threshold is 0.5 for the model.",
     "equations": [], "tables": [], "figures": []}
)
RECIPE = json.dumps({
    "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
    "target_claims": [{"key": "threshold", "value": 0.5, "tolerance": {"type": "abs", "value": 0.01},
                       "source_quote": "threshold is 0.5"}],
    "assumptions": [], "confidence": {"target_claims": "high"},
})
# claim-critic verification response: keep the (grounded) threshold claim
VERIFY = json.dumps({"verdicts": [{"key": "threshold", "keep": True, "reason": ""}]})
PLAN = json.dumps({"approach": "a", "steps": ["s"], "pitfalls": ["p"]})
RECIPE_NO_CLAIMS = json.dumps({
    "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
    "target_claims": [], "assumptions": [], "confidence": {},
})
# source carries no 0.5 literal so the echo critic stays quiet about the produced value
IMPL = json.dumps({
    "files": {"main.py": "import json, os\nv = 1 / 2\njson.dump({'threshold': v}, open(os.environ['REPRO_RESULTS_PATH'], 'w'))\n"},
    "entrypoint": "python main.py", "deps": [], "gpu": False,
})


class StubExecutor:
    """Pretends the artifact ran and produced a matching value."""

    def __init__(self):
        self.calls = 0

    def run(self, artifact, run_dir):
        self.calls += 1
        return ExecutionResult(status="ok", produced={"threshold": 0.5})


class BoomExecutor:
    def run(self, artifact, run_dir):  # pragma: no cover - must never run
        raise AssertionError("executor must not be called for a gated paper")


def _make_pdf(path):
    doc = pymupdf.open()
    # text must contain the claim's source_quote so grounding succeeds
    doc.new_page().insert_text((72, 72), "The threshold is 0.5 for the model.")
    doc.save(str(path))
    doc.close()


def _entry(tmp_path, key="p1"):
    pdf = tmp_path / f"{key}.pdf"
    if not pdf.exists():
        _make_pdf(pdf)
    return PaperEntry(arxiv_id=key, paper_key=key, pdf_path=pdf, title="T")


def _cfg(tmp_path, **kw):
    base = dict(split_name="dev", bench_dir=tmp_path / "bench", max_iterations=2)
    base.update(kw)
    return BenchConfig(**base)


def test_bench_config_budget_defaults():
    cfg = BenchConfig(split_name="dev", bench_dir=__import__("pathlib").Path("x"))
    assert cfg.timeout_s == 300.0
    assert cfg.max_iterations == 7
    assert cfg.max_wall_time_s == 2400.0


def test_run_paper_happy_path(tmp_path):
    cfg = _cfg(tmp_path)
    llm = FakeClient([PAPERDOC, RECIPE, VERIFY, PLAN, IMPL])
    status = run_paper(_entry(tmp_path), llm, lambda d: StubExecutor(), cfg)

    assert status.failure_stage is None
    assert status.repro_status == "reproduced"
    assert status.score == 1.0
    assert all(status.stages[s].status == "ok" for s in ("ingest", "recipe", "gate", "reproduce"))
    paper_dir = cfg.bench_dir / "p1"
    for name in ("status", "paperdoc", "recipe", "gate", "reproduce_result", "final_artifact"):
        assert (paper_dir / f"{name}.json").exists(), name
    # artifacts are valid, loadable models
    PaperDoc.model_validate_json((paper_dir / "paperdoc.json").read_text())
    ReproduceResult.model_validate_json((paper_dir / "reproduce_result.json").read_text())


def test_run_paper_resume_skips_all_llm_work(tmp_path):
    cfg = _cfg(tmp_path)
    run_paper(_entry(tmp_path), FakeClient([PAPERDOC, RECIPE, VERIFY, PLAN, IMPL]), lambda d: StubExecutor(), cfg)

    llm = FakeClient([])  # raises if any call is made
    executor = BoomExecutor()
    status = run_paper(_entry(tmp_path), llm, lambda d: executor, cfg)

    assert llm.calls == []
    assert status.stages["ingest"].status == "skipped_resume"
    assert status.stages["recipe"].status == "skipped_resume"
    assert status.stages["reproduce"].status == "skipped_resume"
    assert status.stages["gate"].status == "ok"  # gate is always recomputed
    assert status.repro_status == "reproduced" and status.score == 1.0  # reloaded from disk


def test_run_paper_ingest_failure(tmp_path):
    cfg = _cfg(tmp_path)
    llm = FakeClient(["not json", "still not json"])  # complete_model retries once
    status = run_paper(_entry(tmp_path), llm, lambda d: BoomExecutor(), cfg)

    assert status.failure_stage == "ingest"
    assert status.stages["ingest"].status == "failed"
    assert status.stages["ingest"].error
    assert "recipe" not in status.stages
    assert not (cfg.bench_dir / "p1" / "paperdoc.json").exists()


def test_run_paper_gate_failure_blocks_reproduce(tmp_path):
    cfg = _cfg(tmp_path)
    llm = FakeClient([PAPERDOC, RECIPE_NO_CLAIMS])
    status = run_paper(_entry(tmp_path), llm, lambda d: BoomExecutor(), cfg)

    assert status.failure_stage == "gate"
    assert "no_target_claims" in status.stages["gate"].error
    assert "reproduce" not in status.stages
    assert (cfg.bench_dir / "p1" / "gate.json").exists()


def test_failed_paper_skipped_on_resume_unless_retry(tmp_path):
    cfg = _cfg(tmp_path)
    run_paper(_entry(tmp_path), FakeClient(["bad", "bad"]), lambda d: BoomExecutor(), cfg)

    # without retry_failed: short-circuit, no LLM calls
    llm = FakeClient([])
    status = run_paper(_entry(tmp_path), llm, lambda d: BoomExecutor(), cfg)
    assert llm.calls == []
    assert status.failure_stage == "ingest"

    # with retry_failed: the failed stage is re-attempted and now succeeds
    cfg_retry = _cfg(tmp_path, retry_failed=True)
    status = run_paper(_entry(tmp_path), FakeClient([PAPERDOC, RECIPE, VERIFY, PLAN, IMPL]), lambda d: StubExecutor(), cfg_retry)
    assert status.failure_stage is None
    assert status.repro_status == "reproduced"


def test_run_bench_continues_after_paper_failure(tmp_path, capsys):
    cfg = _cfg(tmp_path)
    papers = [_entry(tmp_path, "a"), _entry(tmp_path, "b")]
    # paper a fails ingest (2 bad responses), paper b succeeds
    llm = FakeClient(["bad", "bad", PAPERDOC, RECIPE, VERIFY, PLAN, IMPL])
    statuses = run_bench(cfg, papers, llm, lambda d: StubExecutor())

    assert [s.failure_stage for s in statuses] == ["ingest", None]
    assert statuses[1].repro_status == "reproduced"
    assert (cfg.bench_dir / "bench_meta.json").exists()


def test_run_bench_resumes_completed_papers(tmp_path):
    cfg = _cfg(tmp_path)
    papers = [_entry(tmp_path, "a"), _entry(tmp_path, "b")]
    run_paper(papers[0], FakeClient([PAPERDOC, RECIPE, VERIFY, PLAN, IMPL]), lambda d: StubExecutor(), cfg)

    # only paper b consumes responses; paper a resumes from disk
    llm = FakeClient([PAPERDOC, RECIPE, VERIFY, PLAN, IMPL])
    statuses = run_bench(cfg, papers, llm, lambda d: StubExecutor())
    assert not llm._responses  # exactly b's calls were made (ingest + recipe + verify + plan + implement)
    assert [s.repro_status for s in statuses] == ["reproduced", "reproduced"]


def test_run_bench_rejects_split_mismatch(tmp_path):
    cfg = _cfg(tmp_path)
    run_bench(cfg, [], FakeClient([]), lambda d: StubExecutor())
    with pytest.raises(ValueError, match="split"):
        run_bench(_cfg(tmp_path, split_name="test"), [], FakeClient([]), lambda d: StubExecutor())
