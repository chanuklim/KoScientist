# Branch-from-Best Repair + Self-Consistency Nudge — Design

**Date:** 2026-06-16
**Status:** approved (brainstorming), pending implementation plan

## Motivation

The iter12 reproduce-stage deep-dive (59 reached papers, mean 6.3 attempts/paper) found the repair loop is highly inefficient on `numeric_mismatch` (the dominant failure, 60% of non-acceptable):

- **31% of papers (18/59) ended BELOW their best attempt** — a later repair regressed (broke a key that previously passed). The final score is still reported as the best, but the loop fed the regressed attempt's code as the base for the next attempt, compounding drift.
- **61% (36/59) were flat** — no attempt beat attempt-0.
- **266 of ~370 attempts (72%) were "wasted"** — spent after the best attempt was already found.

Root cause: the orchestrator builds each repair prompt from the **latest** attempt's code + blind per-key pass/fail feedback. Because the feedback gives no error direction (blinding), value errors cause the model to drift; when the latest attempt regressed or crashed, the next attempt builds on a worse base.

Concrete code-level mechanisms behind the wrong values (from reading generated `main.py`): canonical/textbook-default substitution (e.g. percolation threshold written as 0.5, exponent as 3.0 instead of computing it), numerical divergence/overflow (e.g. 5.88e16), and degenerate trivial branches (0.0).

Constraints (user-imposed, carried from prior phases): NO external data/code/supplementary injection; NO model upgrade. Execution-budget changes already landed in iter12.

## Goal

Two pipeline-internal levers, both blind-safe, targeting `numeric_mismatch`:

- **Component 1 — Branch-from-best repair:** build the repair prompt from the best-so-far successful attempt (not the latest), and instruct the model to keep the keys already marked OK and fix only the INCORRECT ones. Prevents regression and focuses the remaining budget.
- **Component 2 — Self-consistency + anti-default nudge:** one implementer-prompt instruction telling the model to sanity-check each result (finite, physically sensible range/sign) and to compute hard quantities rather than substitute textbook-default constants. Absorbs the (rejected, too-noisy) standalone "default-value critic" idea as a prompt nudge.

## Non-goals

- No external data/code/supplementary, no model upgrade, no tolerance widening.
- No standalone deterministic "round-number/default-value" critic (round answers are often correct — too many false positives). Its intent lives only in the Component 2 prompt nudge.
- No change to scoring: branch-from-best changes only which artifact/feedback seeds the NEXT attempt. The current attempt is still scored exactly as today (echo critic + verify on the current attempt).

## Component 1 — branch-from-best repair (`src/repro/orchestrator.py`)

### Current behavior
The loop computes `echoed`/`verdict`/`failure_class` for the current attempt, updates `best_verdict`/`best_artifact` (on an ok run with a higher score), then builds `feedback` from the **current** `artifact`/`result`/`verdict` (echo branch or `_build_repair_feedback`, plus the collapse hint).

### Change
1. Track `best_result` alongside the existing `best_verdict`/`best_artifact` (set together whenever best updates).
2. Keep the current attempt's scoring path UNCHANGED: `echoed = find_echoed_outputs(artifact, result.produced)`, `verify(..., echoed_keys=set(echoed))`, `_classify(result, verdict, echoed)` all stay on the current attempt.
3. Choose a **feedback base** for the NEXT attempt:
   - if a best ok attempt exists (`best_artifact is not None`): base = `(best_artifact, best_result, best_verdict)`;
   - else (no ok run yet — only crashes so far): base = the current `(artifact, result, verdict)` so the model can fix the crash.
4. Compute the echo/collapse hints on the BASE (`base_echoed = find_echoed_outputs(base_artifact, base_result.produced) if base_result.status == "ok" else []`; `base_collapsed = find_collapsed_outputs(base_result.produced) if base_result.status == "ok" else []`), and build `feedback` from the base (echo branch if `base_echoed` else `_build_repair_feedback(base_artifact, base_result, base_verdict)`, then append the collapse hint if `base_collapsed`).
5. When the base is a successful run, `_build_repair_feedback`'s ok-branch closing tells the model to KEEP the keys marked OK unchanged and change only the INCORRECT ones (preserving passing keys — the direct fix for the 31% regression).

### Why this is safe / weakly dominant
- When the lineage is improving, best == latest, so the base == current and behavior is unchanged.
- It differs only when the latest attempt regressed or crashed — exactly the cases where feeding the latest is harmful; feeding the best is strictly better.
- Blinding holds: the feedback still shows only the base's own code and per-key OK/INCORRECT (already exposed today) — no target values, tolerances, or error direction.
- Scoring is untouched (current attempt still scored with its own echo critic + verify).

## Component 2 — self-consistency + anti-default nudge (`src/repro/implementer.py`)

Add one instruction to `IMPLEMENT_INSTRUCTIONS` (right after the existing "Never guess or hardcode result values." sentence):

> "Before writing each result, sanity-check it: every value must be finite and in a physically sensible range and sign (e.g. probabilities and fractions in [0, 1], a reported positive exponent stays positive); a non-finite, diverging, or degenerate-zero result means the method is wrong — re-derive it. Do not substitute a textbook-default constant (such as 0.5 or a round integer exponent) for a quantity the paper actually computes — compute it."

Blind-safe (no target values), low cost. Targets the divergence / degenerate-zero / default-substitution mechanisms.

## Verification

### Unit (no network; FakeClient + LocalSubprocessExecutor)
- **Branch-from-best:** a recipe with two claims; attempt 0 is ok and partially correct (one key OK, one INCORRECT → it becomes best); attempt 1 regresses (both keys wrong, distinct marker in its code). Assert the THIRD implement call's prompt contains attempt 0's code marker (the best) and NOT attempt 1's marker, and that the prompt instructs keeping OK keys. Blinding: a withheld target value not produced by the base does not appear.
- **No-ok-yet fallback:** (covered by existing crash-repair tests) when no attempt has run ok, the feedback is built from the latest (crash) attempt — existing `test_reproduce_repairs_runtime_error_then_succeeds` must still pass.
- **Implementer prompt:** `IMPLEMENT_INSTRUCTIONS` contains the self-consistency / anti-default text (regression pin).
- Existing orchestrator/implementer/blinding tests must stay green (FakeClient returns queued responses, so outcomes are unaffected; only feedback content changes).

### Operational (optional, after merge — costly)
dev-70 re-run → `report_iter13.json` vs `report_iter11_definition.json` / `report_iter12.json`: did the regression rate (papers ending below best) and flat rate fall? did any of the ~6 near-miss papers (score ≥0.5, 1–2 failing claims: cond-mat_0205009, _0202208, _9904419, _0412448, _0107420, _9903108) flip to acceptable? change in reproduced/acceptable/mean score; report cost.

## Anti-gaming invariants (unchanged)
1. Blinding — repair feedback shows only the base's own code + per-key OK/INCORRECT; the self-consistency nudge names no values. No target values/tolerances/error direction.
2. Echo critic — unchanged; still scores the current attempt's echoed claims as failed.
3. Anti-collapse — unchanged (now computed on the feedback base).
4. Output contract & executor isolation — untouched.
