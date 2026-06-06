"""Live evaluation: run the real LLM over a paper PDF, ingest -> extract-recipe,
record responses into a cassette, and save artifacts for human review.

NOT a CI test. Requires OPENAI_API_KEY in .env. Usage:
    .venv/bin/python scripts/live_eval.py --pdf path/to/paper.pdf --run-id seed1
"""
from __future__ import annotations

import argparse
from pathlib import Path

from repro import config
from repro.ingestor import ingest_pdf
from repro.llm import CassetteClient, OpenAIClient
from repro.recipe_extractor import extract_recipe
from repro.runstore import RunStore

REPO_ROOT = Path(__file__).resolve().parent.parent  # default paths are cwd-independent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--run-id", dest="run_id", default="seed1")
    ap.add_argument("--runs-dir", dest="runs_dir", default=str(REPO_ROOT / "runs"))
    ap.add_argument("--cassette-dir", dest="cassette_dir", default=str(REPO_ROOT / "tests/fixtures/cassettes"))
    args = ap.parse_args()

    real = OpenAIClient(api_key=config.get_openai_api_key(), model=config.get_model())
    llm = CassetteClient(args.cassette_dir, inner=real)  # records on miss, replays on hit

    store = RunStore(Path(args.runs_dir))
    paper = ingest_pdf(args.pdf, llm, paper_id=args.run_id)
    store.save(args.run_id, "paperdoc", paper)
    print(f"[ingest] {len(paper.equations)} equations, {len(paper.figures)} figures")

    recipe = extract_recipe(paper, llm)
    store.save(args.run_id, "recipe", recipe)
    print(f"[extract] {len(recipe.target_claims)} target claims; confidence={recipe.confidence}")
    for c in recipe.target_claims:
        print(f"  - {c.key} = {c.value} {c.units} (tol {c.tolerance.type} {c.tolerance.value}) [{c.source}]")
    print(f"\nArtifacts saved under {args.runs_dir}/{args.run_id}/. REVIEW the recipe before reproduction.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
