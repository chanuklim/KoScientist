# Definition Injection + claim_critic Result-vs-Descriptive Judgment — Design

**Date:** 2026-06-16
**Status:** approved (brainstorming), pending implementation plan

## Motivation

iter10 dev-70 deep-dive of the 33 final-`numeric_mismatch` papers (130 failed claims, 19 passed within them) found:

- **93.1% of failed claims are genuinely wrong (>5% off)** — only 2.3% would pass at ≤1% rel, so loosening tolerance recovers almost nothing. The ceiling is capability/definition, not tolerance.
- The failure **mechanism** decomposes into strands, two of which are NOT pure arithmetic ability:
  1. **Wrong definition / normalization / sign** dominates (~58% of failed claims: off50-100% 39.2% + OOM 18.5%). The model computes *a* number with the wrong definition of the quantity. Examples: `gamma_regime_2_to_3` target −1 vs produced +1 (sign convention); `logS_F_y190` −9.37 vs +9.37 (sign flip); `broadcast_efficiency` 0.2 vs 85.2 (~400×, un-normalized count vs ratio); `airports_entropy_rate` 3.4 vs 0.63 (log base bits↔nats); `WIS_F_y190` 103.9 vs 406.7 (~4× scale).
  2. **Claim-quality contamination**: review/survey papers leak descriptive dataset facts as "claims". `1011.5950` (epidemiology review) scored 0.86/mostly_reproduced by literal-copying `hiv_network_size=22`, `tasmanian_devil_loggers=46`, `population=1.5M`, `cpu_hours=192` (source_quotes are "Klovdahl (1985) discussed…", "46 devils were fitted…"). These are not reproducible computations; claim_critic wrongly kept them, inflating score and producing a fake numeric_mismatch (`california_aids` 40 vs guessed 1000).

**Root-cause for strand 1:** the implementer (and planner) see, per claim, ONLY `{key, units, source}` from the blinded recipe (`implementer._blinded_recipe_json`). They never see the paper text or the quantity's definition, so they must infer sign/normalization/units from the key name alone. The definition exists in the paper but never reaches the code generator.

## Goal

Two pipeline-internal levers, neither weakening anti-gaming invariants, distinct from model-upgrade and external-code injection:

- **Lever 1 — Definition injection:** extract a qualitative `definition` per claim and pass it (blind-safe) to the implementer/planner so they implement the right quantity.
- **Lever 2 — Result-vs-descriptive judgment:** strengthen `claim_critic` to drop descriptive/cited-dataset facts that aren't reproducible computations.

## Non-goals

- No tolerance widening (recovers only 2.3%; `tolerances never widened` invariant stays).
- No model upgrade, no author-code/supplementary retrieval (scope changes, separately considered).
- No change to echo critic, output contract, or executor isolation.

## Lever 1 — per-claim `definition` field

### Schema (`src/repro/schemas.py`)
- Add `definition: str = ""` to `TargetClaim`. Default empty string for back-compat (legacy recipes/tests unchanged — mirrors how `source_quote` was added).

### Extraction (`src/repro/recipe_extractor.py`)
- Add `definition` to the `target_claims` schema in `EXTRACT_INSTRUCTIONS`.
- Instruction: each claim's `definition` describes the quantity — its **normalization, sign convention, units, ratio-vs-count nature, and how it is measured/computed** — and MUST NOT contain any numeric value or magnitude. (Consistent with the existing "Never restate a target_claim's numeric value anywhere outside target_claims" rule.)

### Blinding boundary (decided)
- **Qualitative definition only**: what the quantity is, normalization, sign convention, units, measurement method. NO numeric value, NO magnitude.
- The definition reveals method, not the answer: it does not contain the target value, tolerance, or the reproduction's error direction/margin, so invariant #1 (blinding) holds.

### Blinding wiring (`src/repro/implementer.py::_blinded_recipe_json`)
- Include `definition` in the per-claim dict: `{key, units, source, definition}`.
- The existing value-token scrub runs over the whole serialized text, so an accidental value inside a definition is still replaced with `[withheld]` — backstop, no extra code.
- `IMPLEMENT_INSTRUCTIONS`: one sentence telling the model to implement each claim per its `definition` (normalization/sign/units).

### Consumption
- Implementer: definition flows in via the blinded recipe + the instruction sentence.
- Planner (`planner.make_plan`): already builds from the value-withheld recipe, so it sees `definition` for free — helps the method plan. Blind-safe.

### Tests
- Blinding regression (`test_implementer_blinding.py`, `test_implementer_feedback.py`): with `definition` present, target value / tolerance / error-direction still never appear in the implementer prompt or feedback; a value accidentally embedded in a definition is scrubbed to `[withheld]`.
- Definition reaches the implementer prompt (positive test).
- Extractor: schema accepts/round-trips `definition` (the extractor is exercised via existing patterns; no network).

## Lever 2 — claim_critic result-vs-descriptive judgment

### Prompt (`src/repro/claim_critic.py::VERIFY_SYSTEM`)
- Add a judgment axis beyond the existing (a)(b)(c): keep only if the quantity is **computed/measured by the paper's own method (reproducible)**, not a **descriptive fact about a cited study or dataset** (e.g. a cited work's network size, dataset sample count, hardware CPU time).
- Descriptive facts → `keep=false`, `reason=descriptive_fact`.
- `_Verdict.reason` is a free string, so add `descriptive_fact` to the reason vocabulary in the prompt only — no schema change.

### Tests
- A descriptive-fact claim (1011.5950-style) is dropped (FakeClient verdict).
- A genuine computed-result claim is kept (regression guard against over-dropping).

## Verification & cost (operational, after merge)

- Unit: full `.venv/bin/pytest` green, including updated blinding tests.
- Operational: dev-70 re-run. The extractor prompt changes → **all recipe-extraction cassettes miss** → real re-extraction of 70 papers + claim_critic + reproduce for passing papers. Likely costlier than the iter10 re-run (~$0.9) because the recipe stage now re-runs live. Keep `paperdoc.json`; reset from `recipe.json` onward.
- Compare vs `runs/bench_dev/report_iter10_claimcritic.json`: did sign/normalization/unit numeric_mismatches drop? did `descriptive_fact` drops appear (and 1011.5950 stop being a fake mostly_reproduced)? change in reproduced/acceptable; report cost.

## Risks

- Small extractor may produce inaccurate or vague definitions, or the implementer may not exploit them → could be a null result like the plan-stage. Distinguished from plan-stage because it adds **genuinely new information** the implementer currently never sees (paper-sourced definitions), not a restatement of the existing blinded recipe.
- Definition text could in principle hint at scale; mitigated by the "no numeric value/magnitude" instruction plus the token-scrub backstop.

## Anti-gaming invariants (unchanged)
1. Blinding — definition is qualitative-only + scrubbed; values/tolerances/error-direction never exposed.
2. Echo critic — untouched (reproduce-stage hardcode safety net stays).
3. Output contract — untouched.
4. Executor isolation — untouched.
