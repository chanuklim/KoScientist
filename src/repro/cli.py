from __future__ import annotations

import argparse
import json
from pathlib import Path

from .executor import LocalSubprocessExecutor
from .runstore import RunStore
from .schemas import CodeArtifact, TargetClaim
from .verifier import verify


def _load_claims(recipe_path: str) -> list[TargetClaim]:
    data = json.loads(Path(recipe_path).read_text())
    return [TargetClaim.model_validate(c) for c in data["target_claims"]]


def cmd_verify(args: argparse.Namespace) -> int:
    artifact = CodeArtifact.model_validate_json(Path(args.artifact).read_text())
    claims = _load_claims(args.recipe)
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
    v.add_argument("--run-id", dest="run_id", default="run1")
    v.add_argument("--runs-dir", dest="runs_dir", default="runs")
    v.add_argument("--timeout", type=float, default=60.0)
    v.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
