# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A paper-reproduction engine ("repro"): given a STEM paper PDF, LLM-driven modules extract a reproduction recipe, generate code from scratch, execute it, and automatically judge whether the paper's key numbers were reproduced within tolerance. Design docs (Korean) live in `docs/superpowers/specs/` (the source of truth) and `docs/superpowers/plans/` (implementation plans); both are dated and iterative (the "plan 1–4" series was just the start — read the newest files for current intent). Iteration narratives and measured results live in `docs/superpowers/experiments/`.

## Commands

Use the repo virtualenv at `.venv/`.

```bash
.venv/bin/pip install -e ".[dev,bench]"    # setup (bench = scientific stack for generated artifacts)
.venv/bin/pytest                            # all tests (no network; uses fakes/cassettes)
.venv/bin/pytest tests/test_orchestrator.py            # one file
.venv/bin/pytest tests/test_critic.py::test_name       # one test
```

CLI (entry point `repro`, defined in `src/repro/cli.py`):

```bash
.venv/bin/repro ingest --pdf paper.pdf --out runs/x/paperdoc.json
.venv/bin/repro extract-recipe --paper runs/x/paperdoc.json --out runs/x/recipe.json
.venv/bin/repro verify-claims --paper runs/x/paperdoc.json --recipe runs/x/recipe.json --out runs/x/recipe.json  # claim-critic filter (grounding + input/mismatch drop)
.venv/bin/repro implement --recipe runs/x/recipe.json --out runs/x/artifact.json
.venv/bin/repro verify --artifact runs/x/artifact.json --recipe runs/x/recipe.json --run-id x
.venv/bin/repro reproduce --recipe runs/x/recipe.json --run-id x   # closed loop: implement→run→verify→repair
```

Benchmark over the 70/30 seed-paper testbed (split committed in `seed/split.json`, generated once by `scripts/make_split.py` — do not regenerate; that leaks the held-out set):

```bash
.venv/bin/repro bench run --split dev                  # sequential + resume; runs/bench_dev/
.venv/bin/repro bench report --bench-dir runs/bench_dev --format md   # per-failure-class triage
.venv/bin/repro bench run --split test --test          # held-out: only after dev iteration freezes
.venv/bin/repro gate --recipe runs/x/recipe.json       # automatic recipe quality checks
```

A second testbed, `seed_recent/` (2024–2025 papers in the *same* statistical-physics/network-science domain), is a memorization-bias control: classic `seed/` papers are highly cited, so a model can echo/hardcode their famous numbers; the recent set isolates the year variable to measure how much of `bench_dev`'s success was memorization. It is one held-out eval corpus (no dev/test partition — `make_eval_split` puts every id in `dev`, `test=[]`), curated by `build_seed_testbed.py collect --domain-filter` (LLM keeps only in-domain papers). Same code path, just point bench at it:

```bash
.venv/bin/repro bench run --split dev --seed-dir seed_recent \
  --manifest seed_recent/manifest.json --split-file seed_recent/split.json --bench-dir runs/bench_recent
```

LLM-backed commands need `OPENAI_API_KEY` (loaded from `.env`); model override via `REPRO_LLM_MODEL` (see `src/repro/config.py`).

Token cost: `OpenAIClient` records each call's token usage and `CassetteClient` persists it into the cassette JSON, so cost is recomputable offline: `repro cost --cassette-dir runs/bench_dev/cassettes` (set `--input-price`/`--output-price` per 1M tokens, or `REPRO_PRICE_INPUT_PER_1M`/`REPRO_PRICE_OUTPUT_PER_1M`). Cassettes recorded before usage logging report no tokens and are flagged.

Live evaluation against the real API (never in CI): `scripts/live_eval.py --pdf runs/seed1.pdf --run-id seed1` — records LLM responses as cassettes under `tests/fixtures/cassettes/` and writes artifacts under `runs/`. `scripts/build_seed_testbed.py collect|download` curates the ~100-paper testbed in `seed/`.

## Architecture

Linear pipeline of modules that communicate **only** via the Pydantic schemas in `src/repro/schemas.py`, wrapped by an orchestrator repair loop:

```
PDF → Ingestor(PaperDoc) → RecipeExtractor(ReproductionRecipe) → Implementer(CodeArtifact)
    → Executor(ExecutionResult) → Verifier(Verdict)
          ↑ Orchestrator (orchestrator.reproduce): repair feedback loop within a Budget
```

- The Ingestor extracts per-page Markdown via `pymupdf4llm` (reading order + tables) plus a page image per page, and stores the raw extracted text in `PaperDoc.source_text`. The bench recipe stage runs RecipeExtractor → `claim_critic.verify_claims` (drops claims whose `source_quote` isn't grounded in `source_text`, then an LLM pass drops input/mismatched claims) → gate, so only well-grounded computed results reach reproduction. Each claim also carries a qualitative `definition` (normalization/sign/units/how-measured, no numeric value) that the extractor fills and `implementer._blinded_recipe_json` forwards blind-safely, so the implementer computes the right quantity (addresses sign/normalization/unit `numeric_mismatch`); and `claim_critic` drops descriptive/cited-dataset facts (`reason=descriptive_fact`) that are not reproducible computations.
- Every intermediate object is serialized to disk via `RunStore` (`runs/<run-id>/`) for human review and resumability.
- `Executor` is a Protocol with two implementations in `executor.py`: `LocalSubprocessExecutor` runs artifact code in the current env, while `VenvExecutor` (used by the benchmark) gives each paper an isolated venv with per-artifact deps. Both enforce the same executor-isolation invariant; a sandboxed Docker/GPU executor is still planned. Modules are designed to be promotable to autonomous agents later — keep the schema boundaries clean.

### LLM layer (`src/repro/llm.py`)

`LLMClient` is a protocol with one method, `complete_json(system, user_parts) -> str`. Implementations: `OpenAIClient` (real, JSON mode), `FakeClient` (queued responses for unit tests), `CassetteClient` (record/replay keyed by request hash; replay-only when no inner client). `complete_model()` validates the response into a Pydantic model and retries once with the validation error fed back. Tests never hit the network — they use `FakeClient` or cassettes in `tests/fixtures/cassettes/`.

### Anti-gaming invariants (do not weaken)

These are deliberate security/integrity properties, each pinned by tests:

1. **Blinding**: the implementer prompt and all repair feedback **never** contain target values, tolerances, or error direction/margin — only the claim keys, sources, and per-key pass/fail. Revealing any of these would let the model bisect to the answer (`test_implementer_blinding.py`, `test_implementer_feedback.py`).
2. **Echo critic**: `critic.find_echoed_outputs` flags any produced value that appears as a literal constant in the generated source (hardcoded answers). The orchestrator passes the flagged keys to `verify(echoed_keys=...)`, which scores each echoed claim as failed — so it earns no credit and cannot lift a paper into a passing tier (attempt classified `suspected_hardcode`). Zero-valued results are never flagged — `0` literals are ubiquitous.

Separately from the anti-gaming critics, `critic.find_collapsed_outputs` is a non-scoring repair aid: when ≥2 distinct output keys hold the same non-zero value (distinct quantities collapsed onto one computation), the orchestrator appends a blind-safe hint ("compute each separately: …") to the repair feedback — it never affects scoring (the verifier already fails wrong values) and names only keys (no target values). The bench execution budget is 300s per attempt, 7 repair iterations, 2400s loop budget (see `BenchConfig` / the `bench run` CLI defaults), and the implementer is steered toward deterministic methods to avoid timeouts.

3. **Output contract**: generated code must write a JSON object of exactly the target-claim keys to `$REPRO_RESULTS_PATH`; the executor only reads keys declared in `artifact.output_keys`, and the CLI rejects artifacts whose `output_keys` don't cover the claims.
4. **Executor isolation**: generated code is untrusted — the subprocess gets a whitelisted env only (no API keys), file writes outside the run dir are rejected as path traversal, and a wall-time limit applies.

Scoring is importance-weighted (`primary`=2, `secondary`=1 in `verifier.py`): a paper is `reproduced` only at weighted score 1.0 with no echoed claims, `mostly_reproduced` at ≥0.8, `partial` above 0, else `failed`. Per-claim judgment stays binary (within tolerance or not); tolerances are set at recipe extraction and never widened.

### Benchmark layer

`src/repro/splits.py` is the single chokepoint for the dev/test split: `select_papers(..., "test")` raises unless `allow_test=True` (wired to the `--test` CLI flag). `src/repro/bench.py` runs ingest → recipe → gate → reproduce per paper with stage-granular resume (artifacts on disk under `runs/bench_<split>/<paper_key>/`, `status.json` rewritten after every stage); all LLM calls go through a `CassetteClient` so re-runs are free. `src/repro/recipe_gate.py` classifies bad recipes as a recipe-stage failure (excluded from reproduce metrics) without ever loosening tolerances. Its `under_specified` rule only counts unstated parameters marked `free=False` (required constants the paper omitted); parameters the extractor marks `free=True` (sweep/control/limit variables the reproduction may choose) are exempt, so the gate no longer over-blocks papers that merely sweep a variable. Input-as-result detection lives in `claim_critic.verify_claims` (paper-aware, per-claim), not in the gate: each claim carries a `restates_param` hint (its value equals an input parameter) and the LLM drops genuine inputs while keeping computed results that merely coincide — replacing the old deterministic `claim_echoes_parameter` gate, which over-blocked duplicated/coincidental values. `VenvExecutor` (in `executor.py`) gives each paper an isolated venv: the host's `[bench]` stack is exposed via a `.pth` link, artifact-declared deps are pip-installed, and any dependency problem is `infra_error` — never a science-metric failure.

### Orchestrator semantics (`src/repro/orchestrator.py`)

Before the repair loop, `reproduce()` generates one blind implementation plan (`planner.make_plan`, built from the value-withheld recipe) and passes it to every `implement_recipe` attempt; planning failure falls back to no plan. The plan is method-level (approach/steps/pitfalls) and never contains target values, so blinding holds.

`reproduce()` never raises on bad LLM output — every attempt becomes a structured `Attempt` and the caller always gets a `ReproduceResult`. It early-returns only on a full `reproduced` (weighted score 1.0); on budget exhaustion it reports the *best* executed attempt by weighted score (status/verdict/artifact mutually consistent). "unreproducible" is reserved for runs where nothing ever executed. Echoed claims are already scored as failed, so a partly-hardcoded attempt simply has a lower honest score. Repair feedback is built from the BEST successful attempt so far (not the latest), and tells the model to keep the keys already marked OK and fix only the INCORRECT ones — so a regressed or crashed attempt never seeds the next one; scoring still reflects each current attempt. The implementer is also nudged to sanity-check results (finite, physically sensible range/sign) and not substitute textbook-default constants.
