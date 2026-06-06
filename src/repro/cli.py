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


def main(argv: list[str] | None = None, llm=None) -> int:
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

    rp = sub.add_parser("reproduce", help="closed-loop: implement -> run -> verify -> repair, within a budget")
    rp.add_argument("--recipe", required=True, help="path to the ReproductionRecipe JSON")
    rp.add_argument("--run-id", dest="run_id", default="run1", help="identifier for this run (default: run1)")
    rp.add_argument("--runs-dir", dest="runs_dir", default="runs", help="base directory for run artifacts (default: runs)")
    rp.add_argument("--max-iterations", dest="max_iterations", type=int, default=5, help="repair attempts (default: 5)")
    rp.add_argument("--max-wall-time", dest="max_wall_time", type=float, default=600.0, help="total budget seconds (default: 600)")
    rp.add_argument("--timeout", type=float, default=60.0, help="per-attempt executor timeout seconds (default: 60)")
    rp.set_defaults(func=cmd_reproduce)

    args = parser.parse_args(argv)
    return args.func(args, llm)


if __name__ == "__main__":
    raise SystemExit(main())
