# Per-Claim Definition Enrichment — Design

**Date:** 2026-06-17
**Status:** approved (brainstorming), pending implementation plan

## Motivation

`numeric_mismatch` is the dominant reproduce-stage failure (iter13: 34 of ~50 final
failures, ~68%). A deep per-case analysis split it into five sub-mechanisms:
① right method but unconverged/imprecise (10–30% off); ② normalization / unit /
order-of-magnitude; ③ sign or wrong analytical branch; ④ degenerate output
(e.g. simulation didn't percolate → 0.0); ⑤ required simulation never fully run.

A 2025–2026 top-venue literature sweep plus an adversarial multi-agent design review
converged on one robust conclusion for our regime (FIXED weak model, blinding, no
external data/code, more compute allowed): **only levers that inject genuinely NEW
paper-sourced INFORMATION have ever moved per-claim accuracy in this project.** The
single precedent is iter11 definition injection (order-of-magnitude errors 24→9,
passed claims 19→41). Orchestration-only levers — iter8 plan-stage, iter9 free-param,
iter14 diversity — were null or within run-to-run noise.

The same review evaluated a proposed execution-time "range gate" (flag a produced
value that violates its quantity's admissible range/sign) and found it likely
low-yield as a standalone lever, for two grounded reasons:

1. It mostly **restates constraints the implementer prompt already carries**, so its
   marginal information is only "you violated it on key K" — the proven-null
   reattribution family, not the proven-effective information family.
2. Crucially, **only ~22% of current claims carry any `definition` at all**, and the
   `[0,1]`/probability vocabulary keyword-matches only ~15% of claims; the `units`
   field is in practice mis-used as free-text prose. So the binding problem is
   **upstream**: definitions are under-populated and under-specified, which would also
   starve any future range gate of coverage.

This design therefore strengthens the *proven* lever directly: make the per-claim
`definition` **mandatory and richer**, capturing each quantity's value-free *expected
mathematical form*, so the implementer is told — blind-safely — the admissible
range / sign / normalization / units of each quantity *before it computes it*.

Constraints (carried): NO model upgrade; NO author code / data / supplementary; the
blinding anti-gaming invariant stays intact; execution budget may grow (not used here).

## Goal

One pipeline-internal, blind-safe lever in `recipe_extractor.EXTRACT_INSTRUCTIONS`, so
that each `target_claim`'s `definition`:

- is populated for **every** claim (not optional/skippable), and
- explicitly states the quantity's **value-free expected form**: admissible
  range/bounds, sign convention, normalization, units/dimension class,
  ratio/count/probability nature, and limiting behaviour where it pins the form,
- while **never** containing the numeric value, its magnitude, or an approximate value.

No schema change. `definition` already flows blind-safely to the implementer via
`implementer._blinded_recipe_json` (per-claim dict `{key, units, source, definition}`),
so a richer `definition` reaches the implementer with no plumbing change — exactly the
iter11 mechanism, strengthened.

## Non-goals

- **No new schema field** (no structured `expected_form` slots). Deferred to avoid the
  iter14-style `ValidationError` cascade (weak model returning dict/list for a new
  field) and to keep a clean single-lever A/B. Structuring is the natural follow-on.
- **No execution-time range gate this iteration.** Deferred until enriched definitions
  give it real coverage; it is the natural next instance once this lands.
- **No implementer / executor / verifier logic change.** The lever is extraction-only
  (one file), which is the cleanest single-lever A/B and matches iter11's proven path
  (enriching `definition` helped *without* an implementer change, because `definition`
  already reaches the implementer). An implementer prompt nudge tying its existing
  generic self-check to the per-claim form is noted as a possible *future* follow-up,
  explicitly **out of scope** here to avoid muddying attribution.
- No change to scoring, the echo critic, the collapse critic, the output contract,
  executor isolation, or tolerances. Tolerances remain set at extraction, never widened.

## Design

### Extraction (`src/repro/recipe_extractor.py`)

Replace the current per-claim `definition` instruction (lines 51–54):

> "For each claim set definition to a short description of WHAT the quantity is — its
> normalization, sign convention, units, whether it is a ratio or a count, and how it
> is measured or computed — so a reproducer computes the right thing. The definition
> MUST NOT contain the numeric value or its magnitude."

with a **mandatory, form-capturing** instruction. Each claim's `definition` MUST be
non-empty and cover, all value-free:

1. **What** the quantity is and how it is measured/computed.
2. **Admissible range / bounds** — e.g. "a probability in [0,1]", "strictly positive",
   "a real number that may be negative", "a percentage in [0,100]".
3. **Sign** convention.
4. **Normalization** — per-node vs total, fraction vs count vs percentage,
   divided-by-what.
5. **Units / dimension class** — dimensionless, a rate, a length, bits vs nats, etc.
6. **Limiting / qualitative behaviour** where it pins the form — e.g. "→1 as N→∞",
   "diverges at the critical point".

Instruct the model to state the ACTUAL form of THIS quantity (including "may be
negative" / "is a percentage 0–100" when true), not a default assumption — so the form
guidance never mis-pins an unusual quantity (a signed exponent, a percentage).

Reiterate the absolute ban, strengthened: the `definition` MUST NOT contain the numeric
value, its magnitude, its order of magnitude, or an approximate/rounded value —
downstream verification is blind. Keep `definition` concise (a few clauses), so it does
not crowd the implementer prompt.

### Blinding (unchanged invariant)

- `definition` carries *form*, not *value*: "a probability in [0,1]" is paper-independent
  physics, not the answer; "≈0.59" would be a leak and is banned.
- Defenses (both retained): the extractor prompt ban above, and the
  `implementer._blinded_recipe_json` value-token scrub that runs over the serialized
  recipe as a backstop.

## Verification

### Unit (no network; FakeClient / cassettes)

- **Prompt pin:** `EXTRACT_INSTRUCTIONS` contains the mandatory-population requirement
  and the form requirements (range, sign, normalization, units) and the reinforced
  no-value ban.
- **Round-trip:** a recipe JSON whose claim carries a rich, form-bearing `definition`
  parses into `ReproductionRecipe`, and `recipe.target_claims[0].definition` is
  preserved and appears in `implementer._blinded_recipe_json(...)` output.
- **Blinding:** a claim with value `0.59` and `definition` = "a percolation threshold, a
  probability in [0,1], dimensionless" → the implementer prompt contains the form text
  but NOT `0.59` / `0.6` / any magnitude token.
- Existing `test_recipe_extractor.py`, `test_implementer_blinding.py`,
  `test_implementer.py` stay green.

### Operational (after merge — costly, real API; never in CI)

Extractor prompt changed → recipes RE-EXTRACT (cassette miss); reset from the recipe
stage. Keep `paperdoc.json`; reset `recipe.json` / `gate.json` / `claims_review.json` /
`reproduce_result.json` / `final_artifact.json` / `repro/` / `status.json`.

```bash
.venv/bin/repro bench run --split dev
.venv/bin/repro bench report --bench-dir runs/bench_dev --format json > runs/bench_dev/report_iter15.json
```

Compare vs the committed iter13 baseline, in priority order:

- **PRIMARY (clean signal):** per-claim mean score over the SAME reached-reproduce set,
  before vs after — the iter11-style confound-free measure.
- **MECHANISTIC:** count claims failing as ② OOM ≥10× / ③ sign-flip / ④ degenerate-0
  (and NaN/inf), before vs after — the enrichment should shrink these specifically.
  Also report `definition` **population rate** (target ~100% vs current ~22%).
- **GUARD:** whole-corpus `acceptable` moves in a 6–11 paper (~0.05) noise band; do NOT
  claim a win from a 1–2 paper bump. Rely on the per-claim mean and the mechanistic
  sub-counts; if the effect is ambiguous, repeat the A/B 2–3× (the previously-deferred
  repeatability run).

## Risks & mitigations

1. **Re-extraction resamples everything** (the recurring confound) → measure per-claim
   on the same papers, never whole-corpus `acceptable`.
2. **Weak model still writes thin definitions** → the prompt makes population
   mandatory; report the population rate; if still low, the lever is correctly judged
   low-yield, not harmful.
3. **`definition` drifts toward leaking value** → reinforced no-value ban + the new
   blinding test; the `_blinded_recipe_json` scrub remains the backstop.
4. **Richer (longer) definitions crowd the implementer prompt** → keep each
   `definition` concise (a few clauses).
5. **Over-specified form misleads an unusual quantity** (signed exponent, percentage)
   → instruct the model to state THIS quantity's actual form, not a default.

## Anti-gaming invariants (unchanged)

1. **Blinding** — `definition` value-free (ban + scrub backstop); no target values,
   tolerances, or error direction/margin anywhere outside `target_claims`.
2. **Echo critic, collapse critic** — untouched.
3. **Output contract & executor isolation** — untouched.
4. **Tolerances** set at extraction, never widened — untouched.
