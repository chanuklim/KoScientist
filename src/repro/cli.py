from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from .executor import LocalSubprocessExecutor
from .runstore import RunStore
from .schemas import CodeArtifact, TargetClaim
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


def cmd_verify(args: argparse.Namespace) -> int:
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="repro")
    sub = parser.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("verify", help="execute a CodeArtifact and score it against a recipe's target_claims")
    v.add_argument("--artifact", required=True, help="path to CodeArtifact JSON")
    v.add_argument("--recipe", required=True, help="path to recipe JSON containing target_claims")
    v.add_argument("--run-id", dest="run_id", default="run1", help="identifier for this run (default: run1)")
    v.add_argument("--runs-dir", dest="runs_dir", default="runs", help="base directory for run artifacts (default: runs)")
    v.add_argument("--timeout", type=float, default=60.0, help="executor wall-time limit in seconds (default: 60)")
    v.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
