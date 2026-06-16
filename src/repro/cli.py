from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from .executor import LocalSubprocessExecutor
from .implementer import implement_recipe
from .ingestor import ingest_pdf
from .orchestrator import reproduce
from .recipe_extractor import extract_recipe
from .runstore import RunStore
from .schemas import Budget, CodeArtifact, PaperDoc, ReproductionRecipe, TargetClaim
from .verifier import verify


def _load_claims(recipe_path: str) -> list[TargetClaim]:
    data = json.loads(Path(recipe_path).read_text())
    return [TargetClaim.model_validate(c) for c in data["target_claims"]]


def missing_output_keys(artifact: CodeArtifact, claims: list[TargetClaim]) -> list[str]:
    """Target-claim keys the artifact does not declare in output_keys.

    Enforces the spec invariant that every checked claim has a declared output.
    A non-empty result means the run would silently fail those claims (the
    executor never exposes an undeclared key), so callers should reject it.
    """
    declared = set(artifact.output_keys)
    return [c.key for c in claims if c.key not in declared]


def _build_llm():
    from . import config
    from .llm import OpenAIClient

    return OpenAIClient(api_key=config.get_openai_api_key(), model=config.get_model())


def _write_output(out_path: str, content: str) -> None:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)  # create the --out parent so we never traceback on write
    path.write_text(content)


def cmd_ingest(args: argparse.Namespace, llm=None) -> int:
    llm = llm or _build_llm()
    try:
        paper = ingest_pdf(args.pdf, llm, paper_id=args.paper_id)
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: model did not return a valid PaperDoc: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:  # pymupdf raises a RuntimeError subclass for non-PDF/corrupt files
        print(f"error: could not read PDF: {exc}", file=sys.stderr)
        return 2
    _write_output(args.out, paper.model_dump_json(indent=2))
    print(f"PaperDoc written to {args.out}")
    return 0


def cmd_extract_recipe(args: argparse.Namespace, llm=None) -> int:
    llm = llm or _build_llm()
    try:
        paper = PaperDoc.model_validate_json(Path(args.paper).read_text())
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: invalid PaperDoc: {exc}", file=sys.stderr)
        return 2
    try:
        recipe = extract_recipe(paper, llm)
    except ValidationError as exc:
        print(f"error: model did not return a valid ReproductionRecipe: {exc}", file=sys.stderr)
        return 2
    _write_output(args.out, recipe.model_dump_json(indent=2))
    print(f"ReproductionRecipe written to {args.out}")
    print("REVIEW the recipe before running reproduction: check assumptions, "
          "confidence, and that target_claims + tolerances match the paper.")
    return 0


def cmd_implement(args: argparse.Namespace, llm=None) -> int:
    llm = llm or _build_llm()
    try:
        recipe = ReproductionRecipe.model_validate_json(Path(args.recipe).read_text())
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: invalid recipe: {exc}", file=sys.stderr)
        return 2
    try:
        artifact = implement_recipe(recipe, llm)
    except ValidationError as exc:
        print(f"error: model did not return a valid CodeArtifact: {exc}", file=sys.stderr)
        return 2
    _write_output(args.out, artifact.model_dump_json(indent=2))
    print(f"CodeArtifact written to {args.out}")
    print("Next: run `repro verify --artifact <out> --recipe <recipe>` to score it.")
    return 0


def cmd_reproduce(args: argparse.Namespace, llm=None) -> int:
    llm = llm or _build_llm()
    try:
        recipe = ReproductionRecipe.model_validate_json(Path(args.recipe).read_text())
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: invalid recipe: {exc}", file=sys.stderr)
        return 2
    if not recipe.target_claims:
        print("error: recipe has no target_claims to reproduce", file=sys.stderr)
        return 2

    store = RunStore(Path(args.runs_dir))
    work_dir = store.run_dir(args.run_id)
    executor = LocalSubprocessExecutor(timeout_s=args.timeout)
    budget = Budget(max_iterations=args.max_iterations, max_wall_time_s=args.max_wall_time)

    result = reproduce(recipe, llm, executor, work_dir, budget=budget)

    store.save(args.run_id, "reproduce_result", result)
    if result.final_artifact is not None:
        store.save(args.run_id, "final_artifact", result.final_artifact)
    score = result.final_verdict.score if result.final_verdict else 0.0
    print(f"status={result.status} iterations={result.iterations_used} stop_reason={result.stop_reason} score={score:.2f}")
    for a in result.attempts:
        print(f"  attempt {a.index}: exec={a.exec_status} verdict={a.verdict_status} ({a.failure_class})")
    return 0 if result.status == "reproduced" else 1


def cmd_verify_claims(args: argparse.Namespace, llm=None) -> int:
    from .claim_critic import apply_review, verify_claims

    llm = llm or _build_llm()
    try:
        paper = PaperDoc.model_validate_json(Path(args.paper).read_text())
        recipe = ReproductionRecipe.model_validate_json(Path(args.recipe).read_text())
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: invalid input: {exc}", file=sys.stderr)
        return 2
    review = verify_claims(paper, recipe, llm)
    filtered = apply_review(recipe, review)
    if args.out:
        _write_output(args.out, filtered.model_dump_json(indent=2))
        print(f"filtered recipe written to {args.out}")
    print(f"kept {len(review.kept)}/{len(recipe.target_claims)} claims")
    for d in review.dropped:
        print(f"  dropped {d['key']}: {d['reason']}")
    return 0


def cmd_gate(args: argparse.Namespace, llm=None) -> int:
    from .recipe_gate import gate_recipe

    try:
        recipe = ReproductionRecipe.model_validate_json(Path(args.recipe).read_text())
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: invalid recipe: {exc}", file=sys.stderr)
        return 2
    result = gate_recipe(recipe)
    print(result.model_dump_json(indent=2))
    return 0 if result.passed else 1


def cmd_verify(args: argparse.Namespace, llm=None) -> int:
    try:
        artifact = CodeArtifact.model_validate_json(Path(args.artifact).read_text())
        claims = _load_claims(args.recipe)
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc.filename}", file=sys.stderr)
        return 2
    except (ValidationError, KeyError, json.JSONDecodeError) as exc:
        print(f"error: invalid input: {exc}", file=sys.stderr)
        return 2

    missing = missing_output_keys(artifact, claims)
    if missing:
        print(
            f"error: artifact.output_keys is missing target claim keys: {missing}",
            file=sys.stderr,
        )
        return 2

    store = RunStore(Path(args.runs_dir))
    run_dir = store.run_dir(args.run_id)

    executor = LocalSubprocessExecutor(timeout_s=args.timeout)
    result = executor.run(artifact, run_dir)
    verdict = verify(result, claims)

    store.save(args.run_id, "execution_result", result)
    store.save(args.run_id, "verdict", verdict)
    print(verdict.model_dump_json(indent=2))
    return 0 if verdict.status == "reproduced" else 1


def cmd_bench_run(args: argparse.Namespace, llm=None) -> int:
    from .bench import BenchConfig, run_bench
    from .executor import VenvExecutor
    from .llm import CassetteClient
    from .splits import load_split, manifest_sha256, select_papers

    try:
        split = load_split(args.split_file)
    except FileNotFoundError:
        print(
            f"error: split file not found: {args.split_file} (generate it with scripts/make_split.py)",
            file=sys.stderr,
        )
        return 2
    try:
        papers = select_papers(
            split, Path(args.manifest), Path(args.seed_dir), args.split, allow_test=args.test
        )
    except PermissionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.paper:
        wanted = set(args.paper)
        papers = [p for p in papers if p.arxiv_id in wanted or p.paper_key in wanted]
        missing = wanted - {p.arxiv_id for p in papers} - {p.paper_key for p in papers}
        if missing:
            print(f"error: papers not in the {args.split} split: {sorted(missing)}", file=sys.stderr)
            return 2
    if args.limit is not None:
        papers = papers[: args.limit]

    bench_dir = Path(args.bench_dir) if args.bench_dir else Path("runs") / f"bench_{args.split}"
    cassette_dir = Path(args.cassette_dir) if args.cassette_dir else bench_dir / "cassettes"
    cfg = BenchConfig(
        split_name=args.split,
        bench_dir=bench_dir,
        cassette_dir=cassette_dir,
        split_sha256=manifest_sha256(Path(args.split_file)),
        timeout_s=args.timeout,
        max_iterations=args.max_iterations,
        max_wall_time_s=args.max_wall_time,
        retry_failed=args.retry_failed,
        offline=args.offline,
    )

    if llm is None:
        inner = None if args.offline else _build_llm()
        llm = CassetteClient(cassette_dir, inner=inner)

    def executor_factory(paper_dir: Path):
        return VenvExecutor(paper_dir / "venv", timeout_s=args.timeout, offline=args.offline)

    try:
        statuses = run_bench(cfg, papers, llm, executor_factory)
    except ValueError as exc:  # bench dir / split mismatch
        print(f"error: {exc}", file=sys.stderr)
        return 2

    outcomes: dict[str, int] = {}
    for s in statuses:
        key = s.repro_status or f"failed@{s.failure_stage}"
        outcomes[key] = outcomes.get(key, 0) + 1
    summary = ", ".join(f"{k}={v}" for k, v in sorted(outcomes.items())) or "no papers selected"
    print(f"bench {args.split}: {len(statuses)} papers — {summary}")
    return 0


def cmd_bench_report(args: argparse.Namespace, llm=None) -> int:
    from .bench import aggregate, render_markdown, render_text

    bench_dir = Path(args.bench_dir)
    try:
        report = aggregate(bench_dir)
    except FileNotFoundError:
        print(f"error: {bench_dir} is not a bench directory (no bench_meta.json)", file=sys.stderr)
        return 2

    if args.format == "json":
        rendered = report.model_dump_json(indent=2) + "\n"
    elif args.format == "md":
        rendered = render_markdown(report, bench_dir, only_class=args.failure_class)
    else:
        rendered = render_text(report)

    if args.out:
        _write_output(args.out, rendered)
        print(f"report written to {args.out}")
    else:
        print(rendered, end="")
    return 0


def cmd_cost(args: argparse.Namespace, llm=None) -> int:
    from . import config
    from .cost import aggregate_usage, estimate_cost

    totals = aggregate_usage(Path(args.cassette_dir))
    print(f"calls: {totals.calls_total} ({totals.calls_with_usage} with usage data)")
    print(f"prompt_tokens: {totals.prompt_tokens}")
    print(f"completion_tokens: {totals.completion_tokens}")

    in_price = args.input_price if args.input_price is not None else config.get_price_input_per_1m()
    out_price = args.output_price if args.output_price is not None else config.get_price_output_per_1m()
    if in_price is not None and out_price is not None:
        cost = estimate_cost(totals, in_price, out_price)
        print(f"estimated cost: ${cost:.4f}  (input ${in_price}/1M, output ${out_price}/1M)")
    else:
        print("set --input-price/--output-price (or REPRO_PRICE_INPUT_PER_1M / "
              "REPRO_PRICE_OUTPUT_PER_1M) for a cost estimate")
    missing = totals.calls_total - totals.calls_with_usage
    if missing:
        print(f"note: {missing} cassette(s) lack usage data (recorded before usage logging); "
              "re-record those calls for a complete total")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="repro")
    sub = parser.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("verify", help="execute a CodeArtifact and score it against a recipe's target_claims")
    v.add_argument("--artifact", required=True, help="path to CodeArtifact JSON")
    v.add_argument("--recipe", required=True, help="path to recipe JSON containing target_claims")
    v.add_argument("--run-id", dest="run_id", default="run1", help="identifier for this run (default: run1)")
    v.add_argument("--runs-dir", dest="runs_dir", default="runs", help="base directory for run artifacts (default: runs)")
    v.add_argument("--timeout", type=float, default=60.0, help="executor wall-time limit in seconds (default: 60)")
    v.set_defaults(func=cmd_verify)

    g = sub.add_parser("ingest", help="extract a PaperDoc JSON from a paper PDF")
    g.add_argument("--pdf", required=True, help="path to the paper PDF")
    g.add_argument("--out", required=True, help="path to write the PaperDoc JSON")
    g.add_argument("--paper-id", dest="paper_id", default=None, help="paper id (default: PDF filename stem)")
    g.set_defaults(func=cmd_ingest)

    e = sub.add_parser("extract-recipe", help="produce a ReproductionRecipe JSON from a PaperDoc")
    e.add_argument("--paper", required=True, help="path to the PaperDoc JSON")
    e.add_argument("--out", required=True, help="path to write the ReproductionRecipe JSON")
    e.set_defaults(func=cmd_extract_recipe)

    im = sub.add_parser("implement", help="generate a runnable CodeArtifact from a ReproductionRecipe")
    im.add_argument("--recipe", required=True, help="path to the ReproductionRecipe JSON")
    im.add_argument("--out", required=True, help="path to write the CodeArtifact JSON")
    im.set_defaults(func=cmd_implement)

    vc = sub.add_parser("verify-claims", help="filter a recipe's target_claims by source-quote grounding + LLM audit")
    vc.add_argument("--paper", required=True, help="path to the PaperDoc JSON")
    vc.add_argument("--recipe", required=True, help="path to the ReproductionRecipe JSON")
    vc.add_argument("--out", default=None, help="write the filtered recipe to this path")
    vc.set_defaults(func=cmd_verify_claims)

    ga = sub.add_parser("gate", help="run automatic quality checks on a ReproductionRecipe")
    ga.add_argument("--recipe", required=True, help="path to the ReproductionRecipe JSON")
    ga.set_defaults(func=cmd_gate)

    rp = sub.add_parser("reproduce", help="closed-loop: implement -> run -> verify -> repair, within a budget")
    rp.add_argument("--recipe", required=True, help="path to the ReproductionRecipe JSON")
    rp.add_argument("--run-id", dest="run_id", default="run1", help="identifier for this run (default: run1)")
    rp.add_argument("--runs-dir", dest="runs_dir", default="runs", help="base directory for run artifacts (default: runs)")
    rp.add_argument("--max-iterations", dest="max_iterations", type=int, default=5, help="repair attempts (default: 5)")
    rp.add_argument("--max-wall-time", dest="max_wall_time", type=float, default=600.0, help="total budget seconds (default: 600)")
    rp.add_argument("--timeout", type=float, default=60.0, help="per-attempt executor timeout seconds (default: 60)")
    rp.set_defaults(func=cmd_reproduce)

    be = sub.add_parser("bench", help="batch evaluation over the seed-paper testbed")
    be_sub = be.add_subparsers(dest="bench_cmd", required=True)

    br = be_sub.add_parser("run", help="run the full pipeline over one side of the dev/test split")
    br.add_argument("--split", required=True, choices=["dev", "test"], help="which side of the split to run")
    br.add_argument("--test", action="store_true",
                    help="explicit opt-in required to touch the held-out test split")
    br.add_argument("--bench-dir", dest="bench_dir", default=None,
                    help="campaign directory (default: runs/bench_<split>)")
    br.add_argument("--seed-dir", dest="seed_dir", default="seed", help="directory containing the paper PDFs")
    br.add_argument("--split-file", dest="split_file", default="seed/split.json")
    br.add_argument("--manifest", default="seed/manifest.json")
    br.add_argument("--paper", action="append", default=None,
                    help="restrict to specific papers (arxiv id or paper key; repeatable)")
    br.add_argument("--limit", type=int, default=None, help="run at most N papers")
    br.add_argument("--retry-failed", dest="retry_failed", action="store_true",
                    help="re-attempt papers with a recorded failure stage")
    br.add_argument("--offline", action="store_true",
                    help="no network: cassette replay only, no pip installs")
    br.add_argument("--timeout", type=float, default=300.0, help="per-attempt executor timeout seconds")
    br.add_argument("--max-iterations", dest="max_iterations", type=int, default=7)
    br.add_argument("--max-wall-time", dest="max_wall_time", type=float, default=2400.0,
                    help="per-paper reproduce budget seconds")
    br.add_argument("--cassette-dir", dest="cassette_dir", default=None,
                    help="LLM record/replay dir (default: <bench-dir>/cassettes)")
    br.set_defaults(func=cmd_bench_run)

    brp = be_sub.add_parser("report", help="aggregate metrics + per-failure-class triage for a bench dir")
    brp.add_argument("--bench-dir", dest="bench_dir", required=True)
    brp.add_argument("--format", choices=["text", "json", "md"], default="text")
    brp.add_argument("--out", default=None, help="write the report to a file instead of stdout")
    brp.add_argument("--class", dest="failure_class", default=None,
                     help="md format: show only this failure-class section")
    brp.set_defaults(func=cmd_bench_report)

    co = sub.add_parser("cost", help="aggregate recorded token usage in a cassette dir and estimate cost")
    co.add_argument("--cassette-dir", dest="cassette_dir", required=True,
                    help="cassette directory (e.g. runs/bench_dev/cassettes)")
    co.add_argument("--input-price", dest="input_price", type=float, default=None,
                    help="USD per 1M input tokens (else REPRO_PRICE_INPUT_PER_1M)")
    co.add_argument("--output-price", dest="output_price", type=float, default=None,
                    help="USD per 1M output tokens (else REPRO_PRICE_OUTPUT_PER_1M)")
    co.set_defaults(func=cmd_cost)

    return parser


def main(argv: list[str] | None = None, llm=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args, llm)


if __name__ == "__main__":
    raise SystemExit(main())
