import json

import pytest

from repro.bench import PaperStatus, StageRecord, aggregate, render_markdown, render_text


def _write(tmp_path, paper_key, status: PaperStatus, extra_files=None):
    d = tmp_path / paper_key
    d.mkdir(parents=True, exist_ok=True)
    (d / "status.json").write_text(status.model_dump_json())
    for name, content in (extra_files or {}).items():
        (d / name).write_text(content)


def _bench_dir(tmp_path):
    (tmp_path / "bench_meta.json").write_text(json.dumps({"split": "dev"}))

    _write(tmp_path, "p_reproduced", PaperStatus(
        paper_key="p_reproduced", arxiv_id="a/1", split="dev", title="Good paper",
        stages={
            "ingest": StageRecord(status="ok", wall_time_s=10.0),
            "recipe": StageRecord(status="ok", wall_time_s=5.0),
            "gate": StageRecord(status="ok"),
            "reproduce": StageRecord(status="ok", wall_time_s=60.0),
        },
        repro_status="reproduced", score=1.0, iterations=2,
        attempt_failure_classes=["runtime_error", "none"], final_failure_class="none",
    ))

    _write(tmp_path, "p_partial", PaperStatus(
        paper_key="p_partial", arxiv_id="a/2", split="dev", title="Hard paper",
        stages={
            "ingest": StageRecord(status="ok", wall_time_s=12.0),
            "recipe": StageRecord(status="ok", wall_time_s=6.0),
            "gate": StageRecord(status="ok"),
            "reproduce": StageRecord(status="ok", wall_time_s=200.0),
        },
        repro_status="partial", score=0.5, iterations=5,
        attempt_failure_classes=["numeric_mismatch"] * 5, final_failure_class="numeric_mismatch",
    ), extra_files={
        "reproduce_result.json": json.dumps({
            "status": "partial", "iterations_used": 5, "stop_reason": "budget_iterations",
            "attempts": [
                {"index": i, "exec_status": "ok", "verdict_status": "partial", "score": 0.5,
                 "failure_class": "numeric_mismatch", "repair_feedback": "qc: your code produced 2.0 (INCORRECT)"}
                for i in range(5)
            ],
        }),
    })

    _write(tmp_path, "p_gatefail", PaperStatus(
        paper_key="p_gatefail", arxiv_id="a/3", split="dev", title="Vague paper",
        stages={
            "ingest": StageRecord(status="ok", wall_time_s=9.0),
            "recipe": StageRecord(status="ok", wall_time_s=4.0),
            "gate": StageRecord(status="failed", error="no_target_claims"),
        },
        failure_stage="gate",
    ), extra_files={
        "gate.json": json.dumps({"passed": False, "reasons": ["no_target_claims"],
                                 "details": {"no_target_claims": "recipe has no target_claims"}}),
    })

    _write(tmp_path, "p_ingestfail", PaperStatus(
        paper_key="p_ingestfail", arxiv_id="a/4", split="dev", title="Scan-only PDF",
        stages={"ingest": StageRecord(status="failed", wall_time_s=3.0, error="ValidationError: bad")},
        failure_stage="ingest",
    ))

    _write(tmp_path, "p_incomplete", PaperStatus(
        paper_key="p_incomplete", arxiv_id="a/5", split="dev", title="Interrupted",
        stages={"ingest": StageRecord(status="ok", wall_time_s=8.0)},
    ))
    return tmp_path


def test_aggregate_counts_and_buckets(tmp_path):
    report = aggregate(_bench_dir(tmp_path))
    assert report.split == "dev"
    assert report.n_papers == 5
    assert report.stage_attrition == {
        "ingest_failed": 1, "recipe_failed": 0, "gate_failed": 1, "reached_reproduce": 2,
    }
    assert report.gate_reasons == {"no_target_claims": 1}
    assert report.repro_outcomes == {"reproduced": 1, "mostly_reproduced": 0, "partial": 1, "failed": 0, "unreproducible": 0}
    # denominator is papers that reached reproduce, NOT all papers
    assert report.repro_rates["reproduced"] == pytest.approx(0.5)
    assert report.incomplete == ["p_incomplete"]


def test_aggregate_score_and_iteration_stats(tmp_path):
    report = aggregate(_bench_dir(tmp_path))
    assert report.scores["mean"] == pytest.approx(0.75)
    assert report.scores["median"] == pytest.approx(0.75)
    assert report.iterations["mean"] == pytest.approx(3.5)
    assert report.failure_class_hist == {"runtime_error": 1, "numeric_mismatch": 5}
    assert report.final_failure_class_hist == {"numeric_mismatch": 1}
    assert report.wall_time_s["total"] == pytest.approx(317.0)


def test_aggregate_requires_bench_meta(tmp_path):
    with pytest.raises(FileNotFoundError):
        aggregate(tmp_path)


def test_render_text_contains_summary(tmp_path):
    report = aggregate(_bench_dir(tmp_path))
    text = render_text(report)
    assert "reached_reproduce" in text and "reproduced" in text


def test_render_markdown_has_triage_sections(tmp_path):
    bench_dir = _bench_dir(tmp_path)
    md = render_markdown(aggregate(bench_dir), bench_dir)
    assert "## numeric_mismatch" in md
    assert "p_partial" in md and "Hard paper" in md
    assert "your code produced 2.0" in md  # last repair feedback snippet
    assert "## gate" in md and "p_gatefail" in md
    assert "## ingest" in md and "p_ingestfail" in md
    assert str(bench_dir / "p_partial" / "recipe.json") in md  # drill-down path


def test_render_markdown_class_filter(tmp_path):
    bench_dir = _bench_dir(tmp_path)
    md = render_markdown(aggregate(bench_dir), bench_dir, only_class="numeric_mismatch")
    assert "## numeric_mismatch" in md
    assert "## ingest" not in md


def test_report_json_roundtrip(tmp_path):
    from repro.bench import BenchReport

    report = aggregate(_bench_dir(tmp_path))
    again = BenchReport.model_validate_json(report.model_dump_json())
    assert again == report


def test_aggregate_counts_mostly_reproduced(tmp_path):
    from repro.bench import PaperStatus, StageRecord, aggregate
    import json
    (tmp_path / "bench_meta.json").write_text(json.dumps({"split": "dev"}))

    def w(key, status, score):
        d = tmp_path / key
        d.mkdir()
        (d / "status.json").write_text(PaperStatus(
            paper_key=key, arxiv_id="a/" + key, split="dev",
            stages={"ingest": StageRecord(status="ok"), "recipe": StageRecord(status="ok"),
                    "gate": StageRecord(status="ok"), "reproduce": StageRecord(status="ok")},
            repro_status=status, score=score, iterations=1,
            attempt_failure_classes=["numeric_mismatch"], final_failure_class="numeric_mismatch",
        ).model_dump_json())

    w("p1", "reproduced", 1.0)
    w("p2", "mostly_reproduced", 0.85)
    w("p3", "partial", 0.4)
    report = aggregate(tmp_path)
    assert report.repro_outcomes["mostly_reproduced"] == 1
    assert report.repro_outcomes["reproduced"] == 1
    assert abs(report.repro_rates["acceptable"] - (2 / 3)) < 1e-9


def test_aggregate_counts_claim_drop_reasons(tmp_path):
    (tmp_path / "bench_meta.json").write_text(json.dumps({"split": "dev"}))
    base_stages = {
        "ingest": StageRecord(status="ok"), "recipe": StageRecord(status="ok"),
        "gate": StageRecord(status="ok"), "reproduce": StageRecord(status="ok"),
    }
    _write(tmp_path, "p1", PaperStatus(
        paper_key="p1", arxiv_id="a/1", split="dev", stages=base_stages,
        repro_status="partial", score=0.5, iterations=1,
        attempt_failure_classes=["numeric_mismatch"], final_failure_class="numeric_mismatch",
    ), extra_files={"claims_review.json": json.dumps({"kept": [], "dropped": [
        {"key": "internet_pc", "reason": "requires_external_dataset"},
        {"key": "cited_size", "reason": "descriptive_fact"},
    ]})})
    _write(tmp_path, "p2", PaperStatus(
        paper_key="p2", arxiv_id="a/2", split="dev", stages=base_stages,
        repro_status="failed", score=0.0, iterations=1,
        attempt_failure_classes=["numeric_mismatch"], final_failure_class="numeric_mismatch",
    ), extra_files={"claims_review.json": json.dumps({"kept": [], "dropped": [
        {"key": "www_pc", "reason": "requires_external_dataset"},
    ]})})

    report = aggregate(tmp_path)
    assert report.claim_drop_reasons == {"descriptive_fact": 1, "requires_external_dataset": 2}
    assert "requires_external_dataset=2" in render_text(report)
