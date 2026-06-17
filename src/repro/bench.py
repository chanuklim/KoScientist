from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Literal, Optional

from pydantic import BaseModel, Field

from .executor import Executor
from .ingestor import ingest_pdf
from .llm import LLMClient
from .orchestrator import reproduce
from .claim_critic import apply_review, verify_claims
from .recipe_extractor import extract_recipe
from .recipe_gate import gate_recipe
from .runstore import RunStore
from .schemas import Budget, PaperDoc, ReproduceResult, ReproductionRecipe
from .splits import PaperEntry

_ERROR_CHARS = 500

Stage = Literal["ingest", "recipe", "gate", "reproduce"]


class StageRecord(BaseModel):
    status: Literal["ok", "failed", "skipped_resume"]
    wall_time_s: float = 0.0
    error: str = ""


class PaperStatus(BaseModel):
    """Per-paper source of truth for the bench run, rewritten after every stage
    so an interrupted campaign resumes at stage granularity."""

    paper_key: str
    arxiv_id: str
    split: Literal["dev", "test"]
    title: str = ""
    stages: dict[str, StageRecord] = Field(default_factory=dict)
    # the stage that prevented a reproduce outcome; None once reproduce ran
    failure_stage: Optional[Stage] = None
    repro_status: Optional[str] = None  # reproduced | mostly_reproduced | partial | failed | unreproducible
    score: Optional[float] = None
    iterations: Optional[int] = None
    attempt_failure_classes: list[str] = Field(default_factory=list)
    final_failure_class: Optional[str] = None
    updated_at: str = ""


class BenchConfig(BaseModel):
    split_name: Literal["dev", "test"]
    bench_dir: Path
    cassette_dir: Optional[Path] = None  # informational; LLM wiring happens in the CLI
    split_sha256: str = ""
    timeout_s: float = 300.0
    max_iterations: int = 7
    max_wall_time_s: float = 2400.0
    retry_failed: bool = False
    offline: bool = False


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _try_load(store: RunStore, paper_key: str, name: str, model_cls):
    try:
        return store.load(paper_key, name, model_cls)
    except Exception:
        return None  # missing or unparseable -> stage must (re)run


class _StageFailed(Exception):
    """Internal control flow: stage recorded as failed, stop this paper."""


def _run_stage(status: PaperStatus, store: RunStore, stage: Stage, fn: Callable[[], object]):
    """Execute one stage, recording timing/errors and persisting status.

    Any exception (LLM validation error, API error, cassette miss, pymupdf
    failure, ...) marks the stage failed and stops THIS paper only — a batch
    campaign must survive every per-paper failure mode."""
    start = time.monotonic()
    try:
        result = fn()
    except Exception as exc:
        status.stages[stage] = StageRecord(
            status="failed",
            wall_time_s=time.monotonic() - start,
            error=f"{type(exc).__name__}: {exc}"[:_ERROR_CHARS],
        )
        status.failure_stage = stage
        _save_status(store, status)
        raise _StageFailed() from exc
    status.stages[stage] = StageRecord(status="ok", wall_time_s=time.monotonic() - start)
    _save_status(store, status)
    return result


def _save_status(store: RunStore, status: PaperStatus) -> None:
    status.updated_at = _now()
    store.save(status.paper_key, "status", status)


def _fill_repro_fields(status: PaperStatus, result: ReproduceResult) -> None:
    status.repro_status = result.status
    status.score = result.final_verdict.score if result.final_verdict else 0.0
    status.iterations = result.iterations_used
    status.attempt_failure_classes = [a.failure_class for a in result.attempts]
    status.final_failure_class = result.attempts[-1].failure_class if result.attempts else None


def run_paper(
    entry: PaperEntry,
    llm: LLMClient,
    executor_factory: Callable[[Path], Executor],
    cfg: BenchConfig,
) -> PaperStatus:
    store = RunStore(cfg.bench_dir)
    paper_dir = store.run_dir(entry.paper_key)

    previous = _try_load(store, entry.paper_key, "status", PaperStatus)
    if previous is not None and previous.failure_stage is not None and not cfg.retry_failed:
        return previous  # known-failed paper: don't burn budget without --retry-failed

    status = PaperStatus(
        paper_key=entry.paper_key, arxiv_id=entry.arxiv_id, split=cfg.split_name, title=entry.title
    )

    try:
        # ingest
        paper = _try_load(store, entry.paper_key, "paperdoc", PaperDoc)
        if paper is not None:
            status.stages["ingest"] = StageRecord(status="skipped_resume")
        else:
            paper = _run_stage(
                status, store, "ingest",
                lambda: ingest_pdf(entry.pdf_path, llm, paper_id=entry.paper_key),
            )
            store.save(entry.paper_key, "paperdoc", paper)

        # recipe: extract, then verify/filter claims (drop ungrounded or input/
        # mismatched claims) so only well-grounded results reach reproduction.
        recipe = _try_load(store, entry.paper_key, "recipe", ReproductionRecipe)
        if recipe is not None:
            status.stages["recipe"] = StageRecord(status="skipped_resume")
        else:
            def _extract_and_verify() -> ReproductionRecipe:
                raw = extract_recipe(paper, llm)
                review = verify_claims(paper, raw, llm)
                store.save(entry.paper_key, "claims_review", review)
                return apply_review(raw, review)

            recipe = _run_stage(status, store, "recipe", _extract_and_verify)
            store.save(entry.paper_key, "recipe", recipe)

        # gate: always recomputed — it is cheap and deterministic, so improving the
        # gate rules retroactively reclassifies papers on the next resume pass
        # without redoing any LLM work.
        gate = gate_recipe(recipe)
        store.save(entry.paper_key, "gate", gate)
        if not gate.passed:
            status.stages["gate"] = StageRecord(status="failed", error=", ".join(gate.reasons)[:_ERROR_CHARS])
            status.failure_stage = "gate"
            _save_status(store, status)
            return status
        status.stages["gate"] = StageRecord(status="ok")
        _save_status(store, status)

        # reproduce
        result = _try_load(store, entry.paper_key, "reproduce_result", ReproduceResult)
        if result is not None:
            status.stages["reproduce"] = StageRecord(status="skipped_resume")
        else:
            executor = executor_factory(paper_dir)
            budget = Budget(max_iterations=cfg.max_iterations, max_wall_time_s=cfg.max_wall_time_s)
            result = _run_stage(
                status, store, "reproduce",
                lambda: reproduce(recipe, llm, executor, paper_dir / "repro", budget=budget),
            )
            store.save(entry.paper_key, "reproduce_result", result)
            if result.final_artifact is not None:
                store.save(entry.paper_key, "final_artifact", result.final_artifact)
        _fill_repro_fields(status, result)
        _save_status(store, status)
    except _StageFailed:
        pass  # already recorded on status; move on to the next paper
    return status


def _check_or_write_meta(cfg: BenchConfig) -> None:
    meta_path = cfg.bench_dir / "bench_meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
        if meta.get("split") != cfg.split_name:
            raise ValueError(
                f"bench dir {cfg.bench_dir} was created for split {meta.get('split')!r}, "
                f"refusing to mix in split {cfg.split_name!r}"
            )
        return
    cfg.bench_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "split": cfg.split_name,
        "split_sha256": cfg.split_sha256,
        "created_at": _now(),
        "config": json.loads(cfg.model_dump_json()),
    }
    meta_path.write_text(json.dumps(meta, indent=2))


def run_bench(
    cfg: BenchConfig,
    papers: list[PaperEntry],
    llm: LLMClient,
    executor_factory: Callable[[Path], Executor],
) -> list[PaperStatus]:
    """Sequential campaign over papers; every paper ends in a recorded status."""
    _check_or_write_meta(cfg)
    statuses: list[PaperStatus] = []
    for i, entry in enumerate(papers, start=1):
        status = run_paper(entry, llm, executor_factory, cfg)
        statuses.append(status)
        outcome = status.repro_status or f"failed@{status.failure_stage}"
        score = f" score={status.score:.2f}" if status.score is not None else ""
        print(f"[{i}/{len(papers)}] {entry.paper_key}: {outcome}{score}")
    return statuses


# ---------------------------------------------------------------------------
# Aggregation & reporting
# ---------------------------------------------------------------------------

_REPRO_OUTCOMES = ("reproduced", "mostly_reproduced", "partial", "failed", "unreproducible")


class BenchReport(BaseModel):
    """Campaign metrics. Every paper lands in exactly one stage_attrition bucket,
    so 'is it the LLM, the recipe, or the reproduction?' is answerable at a glance.
    JSON-serializable for diffing across prompt/pipeline iterations."""

    split: str
    n_papers: int
    stage_attrition: dict[str, int]
    gate_reasons: dict[str, int]
    repro_outcomes: dict[str, int]
    repro_rates: dict[str, float]  # denominator: papers that reached reproduce
    scores: dict[str, float]
    failure_class_hist: dict[str, int]  # over all attempts ("none" excluded)
    final_failure_class_hist: dict[str, int]  # last attempt of non-reproduced papers
    iterations: dict[str, float]
    wall_time_s: dict[str, float]
    incomplete: list[str]  # no terminal state (interrupted mid-run)
    # claim_critic drops tallied across all papers (claims_review.json); default keeps
    # legacy report JSON loadable.
    claim_drop_reasons: dict[str, int] = Field(default_factory=dict)


def load_statuses(bench_dir: Path) -> list[PaperStatus]:
    return [
        PaperStatus.model_validate_json(p.read_text())
        for p in sorted(Path(bench_dir).glob("*/status.json"))
    ]


def _mean_median(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    n = len(ordered)
    median = ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2
    return {"mean": sum(ordered) / n, "median": median}


def aggregate(bench_dir: Path) -> BenchReport:
    bench_dir = Path(bench_dir)
    meta = json.loads((bench_dir / "bench_meta.json").read_text())  # missing -> FileNotFoundError
    statuses = load_statuses(bench_dir)

    attrition = {"ingest_failed": 0, "recipe_failed": 0, "gate_failed": 0, "reached_reproduce": 0}
    gate_reasons: dict[str, int] = {}
    claim_drop_reasons: dict[str, int] = {}
    outcomes = {k: 0 for k in _REPRO_OUTCOMES}
    failure_hist: dict[str, int] = {}
    final_hist: dict[str, int] = {}
    scores: list[float] = []
    iterations: list[float] = []
    per_stage_wall: dict[str, float] = {}
    incomplete: list[str] = []

    for s in statuses:
        for stage, rec in s.stages.items():
            per_stage_wall[stage] = per_stage_wall.get(stage, 0.0) + rec.wall_time_s
        try:
            review = json.loads((bench_dir / s.paper_key / "claims_review.json").read_text())
            for d in review.get("dropped", []):
                reason = d.get("reason", "rejected")
                claim_drop_reasons[reason] = claim_drop_reasons.get(reason, 0) + 1
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        if s.failure_stage is not None:
            attrition[f"{s.failure_stage}_failed"] = attrition.get(f"{s.failure_stage}_failed", 0) + 1
            if s.failure_stage == "gate":
                try:
                    gate = json.loads((bench_dir / s.paper_key / "gate.json").read_text())
                    for reason in gate.get("reasons", []):
                        gate_reasons[reason] = gate_reasons.get(reason, 0) + 1
                except (FileNotFoundError, json.JSONDecodeError):
                    gate_reasons["<gate.json unreadable>"] = gate_reasons.get("<gate.json unreadable>", 0) + 1
            continue
        if s.repro_status is None:
            incomplete.append(s.paper_key)
            continue
        attrition["reached_reproduce"] += 1
        outcomes[s.repro_status] = outcomes.get(s.repro_status, 0) + 1
        if s.score is not None:
            scores.append(s.score)
        if s.iterations is not None:
            iterations.append(float(s.iterations))
        for cls in s.attempt_failure_classes:
            if cls != "none":
                failure_hist[cls] = failure_hist.get(cls, 0) + 1
        if s.repro_status != "reproduced" and s.final_failure_class:
            final_hist[s.final_failure_class] = final_hist.get(s.final_failure_class, 0) + 1

    reached = attrition["reached_reproduce"]
    score_stats = _mean_median(scores)
    for lo in range(5):  # distribution buckets: hist_0.0-0.2 .. hist_0.8-1.0
        low, high = lo / 5, (lo + 1) / 5
        in_bucket = [v for v in scores if (low <= v < high) or (lo == 4 and v == 1.0)]
        score_stats[f"hist_{low:.1f}-{high:.1f}"] = float(len(in_bucket))

    total_wall = sum(per_stage_wall.values())
    wall = {"total": total_wall, "per_paper_mean": total_wall / len(statuses) if statuses else 0.0}
    wall.update({f"stage_{k}": v for k, v in sorted(per_stage_wall.items())})

    rates = {k: v / reached for k, v in outcomes.items()} if reached else {}
    if reached:
        rates["acceptable"] = (outcomes["reproduced"] + outcomes["mostly_reproduced"]) / reached

    return BenchReport(
        split=meta.get("split", "?"),
        n_papers=len(statuses),
        stage_attrition=attrition,
        gate_reasons=dict(sorted(gate_reasons.items())),
        repro_outcomes=outcomes,
        repro_rates=rates,
        scores=score_stats,
        failure_class_hist=dict(sorted(failure_hist.items())),
        final_failure_class_hist=dict(sorted(final_hist.items())),
        iterations=_mean_median(iterations),
        wall_time_s=wall,
        incomplete=sorted(incomplete),
        claim_drop_reasons=dict(sorted(claim_drop_reasons.items())),
    )


def render_text(report: BenchReport) -> str:
    lines = [f"bench report — split={report.split}, papers={report.n_papers}", ""]
    lines.append("stage attrition:")
    for k, v in report.stage_attrition.items():
        lines.append(f"  {k}: {v}")
    if report.gate_reasons:
        lines.append("gate reasons: " + ", ".join(f"{k}={v}" for k, v in report.gate_reasons.items()))
    if report.claim_drop_reasons:
        lines.append("claim drops (claim_critic): "
                     + ", ".join(f"{k}={v}" for k, v in report.claim_drop_reasons.items()))
    lines.append("reproduce outcomes (of papers that reached reproduce):")
    for k in _REPRO_OUTCOMES:
        rate = report.repro_rates.get(k)
        rate_s = f" ({rate:.0%})" if rate is not None else ""
        lines.append(f"  {k}: {report.repro_outcomes.get(k, 0)}{rate_s}")
    if "acceptable" in report.repro_rates:
        lines.append(f"  acceptable (reproduced+mostly): {report.repro_rates['acceptable']:.0%}")
    if "mean" in report.scores:
        lines.append(f"score: mean={report.scores['mean']:.2f} median={report.scores.get('median', 0):.2f}")
    if report.iterations:
        lines.append(f"iterations: mean={report.iterations.get('mean', 0):.1f}")
    if report.failure_class_hist:
        lines.append("failure classes (all attempts): "
                     + ", ".join(f"{k}={v}" for k, v in report.failure_class_hist.items()))
    lines.append(f"wall time: {report.wall_time_s.get('total', 0):.0f}s total")
    if report.incomplete:
        lines.append(f"incomplete (resume to finish): {', '.join(report.incomplete)}")
    return "\n".join(lines) + "\n"


def _last_feedback(bench_dir: Path, paper_key: str) -> str:
    try:
        result = ReproduceResult.model_validate_json(
            (bench_dir / paper_key / "reproduce_result.json").read_text()
        )
    except Exception:
        return ""
    return result.attempts[-1].repair_feedback if result.attempts else ""


def render_markdown(report: BenchReport, bench_dir: Path, only_class: str | None = None) -> str:
    """Triage view: one section per failure class so prompt/pipeline iteration can
    target the dominant class. Target values shown here are for the HUMAN only —
    nothing from this report feeds back into any prompt."""
    bench_dir = Path(bench_dir)
    statuses = load_statuses(bench_dir)

    sections: dict[str, list[PaperStatus]] = {}
    for s in statuses:
        if s.failure_stage is not None:
            sections.setdefault(s.failure_stage, []).append(s)
        elif s.repro_status is not None and s.repro_status != "reproduced" and s.final_failure_class:
            sections.setdefault(s.final_failure_class, []).append(s)

    lines = [f"# bench report — split={report.split}", "", "```", render_text(report).rstrip(), "```", ""]
    for cls in sorted(sections):
        if only_class is not None and cls != only_class:
            continue
        papers = sections[cls]
        lines.append(f"## {cls} ({len(papers)})")
        lines.append("")
        for s in papers:
            paper_dir = bench_dir / s.paper_key
            score = f" score={s.score:.2f}" if s.score is not None else ""
            iters = f" iterations={s.iterations}" if s.iterations is not None else ""
            lines.append(f"### {s.paper_key} — {s.title}{score}{iters}")
            stage_error = s.stages.get(s.failure_stage).error if s.failure_stage in s.stages else ""
            if stage_error:
                lines.append(f"- error: `{stage_error}`")
            feedback = _last_feedback(bench_dir, s.paper_key)
            if feedback:
                lines.append(f"- last repair feedback: {feedback}")
            lines.append(f"- recipe: {paper_dir / 'recipe.json'}")
            lines.append(f"- attempts: {paper_dir / 'repro'}")
            lines.append("")
    return "\n".join(lines) + "\n"
