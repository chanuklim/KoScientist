# Per-Claim Conditions + Sweep Classification + Diversity Injection — Design

**Date:** 2026-06-17
**Status:** approved (brainstorming), pending implementation plan

## Motivation

Two opus multi-agent audits of gpt-5.4-mini's extracted recipes (against paper source_text, adversarial re-verify) showed extraction is NOT the bottleneck — target values 97.0% correct, method 98.6% faithful, parameters 95.7% clean — but surfaced two precise, fixable gaps; and the iter13 reproduce result surfaced a third:

1. **Per-claim conditioning constants are lost to blinding (the `0909.3811` finding).** A target value often comes from a specific figure panel that fixes constants (e.g. κ=2.1, r=0.15, τ=2). The extractor captured these only inside the claim's `source_quote`, but `implementer._blinded_recipe_json` rebuilds each claim as `{key, units, source, definition}` and DROPS `source_quote` — so the implementer never receives them. Result: 4 of 6 claims in `0909.3811` are unreproducible despite the extractor "seeing" the constants.
2. **Sweep/control variables misclassified as fixed constants.** 10 audited parameter issues were a swept control variable (σ, α, δ) pinned to a single value instead of `free=true`, so the reproduction may not sweep the axis it should.
3. **Branch-from-best (iter13) reduced regressions (18→6) but increased stagnation (flat 36→44).** Anchoring every repair to the best attempt cuts exploration; some papers now loop on the same near-miss.

Constraints (carried): NO external data/code/supplementary, NO model upgrade.

## Goal

Three pipeline-internal levers, shipped together (one re-extraction verifies all three), all blind-safe:

- **#1 — Per-claim `conditions`:** capture the fixed input values that pin each claim, and pass them through blinding so the implementer can set up the right panel.
- **#2 — Sweep classification:** strengthen the extractor prompt so graph-axis / swept control variables are `free=true`.
- **#3 — Diversity injection:** after 2 consecutive non-improving attempts, spend ONE attempt on a fundamentally different approach (ignore the best code), then resume branch-from-best — restoring exploration without undoing regression-prevention.

## Non-goals

- No external data/code, no model upgrade, no tolerance changes.
- No change to scoring, the echo critic, anti-collapse critic, output contract, or executor isolation.
- `conditions` is NOT used in verification — it only informs the implementer.

## #1 — per-claim `conditions` field

### Schema (`src/repro/schemas.py`)
Add to `TargetClaim`, after `definition` and before `importance`:
```python
    conditions: str = ""
```
Free-text, e.g. `"kappa=2.1, r=0.15, tau swept"`. Default `""` (back-compat).

### Extraction (`src/repro/recipe_extractor.py`)
- Add `conditions` to the `target_claims` schema listing in `EXTRACT_INSTRUCTIONS`.
- Instruction: for each claim, set `conditions` to the fixed INPUT values that pin THIS specific result — e.g. the figure-panel settings, the parameter values held fixed to produce this number. List inputs only; never include the result value itself. Leave `""` if the claim is computed under the recipe's general parameters with no special per-claim setup.

### Blinding (`src/repro/implementer.py::_blinded_recipe_json`)
- Include `conditions` in the per-claim dict: `{key, units, source, definition, conditions}`.
- `conditions` holds INPUT values (κ, r, τ), not the result, so it is blind-safe by construction; the existing value-token scrub still runs over the whole serialized text as a backstop for any accidental target-value leak.
- `IMPLEMENT_INSTRUCTIONS`: one sentence — when a target_claim has `conditions`, set those inputs to the stated values when computing that claim (different claims may need different conditions / figure panels).

## #2 — sweep/control variable classification (`src/repro/recipe_extractor.py`)

Strengthen the parameter-classification guidance in `EXTRACT_INSTRUCTIONS`: a parameter the paper VARIES — plotted on a figure axis, swept, or iterated across panels — is a control variable and must be `free=true` (stated=false), NOT pinned to a single value, even when one figure uses a specific value. (A genuine fixed physical constant the paper sets once stays stated=true.)

## #3 — diversity injection on stagnation (`src/repro/orchestrator.py`)

### Tracking
Add a `stagnation` counter (init 0). After each attempt:
- if it set a NEW best (ok run with score > previous best, or first ok) → `stagnation = 0`;
- otherwise (ok-but-not-better, or a crash/timeout) → `stagnation += 1`.

### Injection
When building the NEXT attempt's feedback:
- if `stagnation >= 2`: use a DIVERSIFY feedback instead of the branch-from-best feedback, and reset `stagnation = 0`. The diversify feedback is blind (no values): "Your last attempts converged to the same result without matching the targets. Discard the previous code and try a FUNDAMENTALLY DIFFERENT method / derivation / algorithm for the quantities that are still incorrect." It does NOT include the best code (deliberately, to break the basin).
- else: the existing branch-from-best feedback (unchanged).

This fires at most once per 3 attempts, so with the 7-iteration budget a paper diversifies ~twice. Branch-from-best (regression prevention) remains the default; diversity only triggers on genuine stagnation.

## Verification

### Unit (no network; FakeClient + LocalSubprocessExecutor)
- #1 blinding: a claim with `conditions="kappa=2.1, r=0.15"` → the conditions text reaches the implementer prompt, while the claim's target value/tolerance still never appear.
- #1 extractor round-trip: a recipe JSON with a claim `conditions` parses so `recipe.target_claims[0].conditions` is set.
- #2 prompt pin: `EXTRACT_INSTRUCTIONS` contains the sweep→free=true guidance.
- #3 diversity: a recipe where attempts never improve → after 2 non-improving attempts the next implement prompt contains the diversify instruction ("FUNDAMENTALLY DIFFERENT") and not the best code; and a run where attempt-0 is best and a later attempt improves resets the counter (no premature diversify). Blinding holds (no target values in the diversify prompt).
- Existing orchestrator/implementer/blinding/extractor tests stay green.

### Operational (optional, after merge — costly)
The extractor prompt changed → recipes RE-EXTRACT (cassette miss); reset from the recipe stage. Keep `paperdoc.json`; reset `recipe.json`/`gate.json`/`claims_review.json`/`reproduce_result.json`/`final_artifact.json`/`repro/`/`status.json`.
```bash
.venv/bin/repro bench run --split dev
.venv/bin/repro bench report --bench-dir runs/bench_dev --format json > runs/bench_dev/report_iter14.json
```
Compare vs `report_iter13.json`: did `0909.3811`'s Fig.2 panel claims (tau_c_a, r_c_b, tau_c_c, r_c_d) become reproducible? did flat-rate fall (diversity working) while regressions stay low? change in reproduced/acceptable/mean. NOTE: three changes ship together, so attribution is muddier (accepted); the `0909.3811` panel check isolates #1, the flat-rate isolates #3.

## Anti-gaming invariants (unchanged)
1. Blinding — `conditions` carries inputs only (+ token-scrub backstop); the diversify feedback names no values; the existing claim blinding ({key,units,source,definition,conditions}, target value/tolerance withheld) holds.
2. Echo critic, anti-collapse critic — untouched.
3. Output contract & executor isolation — untouched.
