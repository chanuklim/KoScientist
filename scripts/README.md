# Live evaluation

`live_eval.py` runs the real LLM over a paper PDF (ingest -> extract-recipe),
records responses into a cassette under `tests/fixtures/cassettes/`, and saves
`paperdoc.json` + `recipe.json` under `runs/<run-id>/` for human review.

Not run in CI (needs `OPENAI_API_KEY` and makes real API calls).

## Run on the seed paper (Newman et al., percolation)

1. Download the seed PDF (arXiv:cond-mat/0007300) to e.g. `runs/seed1.pdf`.
2. `.venv/bin/python scripts/live_eval.py --pdf runs/seed1.pdf --run-id seed1`
3. Inspect `runs/seed1/recipe.json`: are the target_claims, tolerances, and
   assumptions faithful to the paper? Hand-label a golden recipe from this for
   future regression use.
