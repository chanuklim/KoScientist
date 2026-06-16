# Execution Budget + Anti-Collapse Critic — Design

**Date:** 2026-06-16
**Status:** approved (brainstorming), pending implementation plan

## Motivation

The iter11 reproduce-stage failure trace (dev-70, 59 reached papers, 273 attempts) found two pipeline-internal bottlenecks fixable without external data or a model upgrade:

- **Execution failures (Bottleneck 1):** 24% of attempts never ran cleanly — timeout 36/273 (13.2%), runtime_error 18 (6.6%), implement_error 11 (4.0%). ~10 papers (17% of reached) ended in a non-numeric execution class and were never judged on their numbers. The implementer prompt says "about 90 seconds" while the bench executor allows 120s — a mismatch — and many papers brute-force simulate and never converge in time.
- **Collapsed/degenerate outputs (Bottleneck 2):** within the 33 numeric_mismatch papers (106 failed claims), 25% of failed claims (13 papers) are duplicate produced-values across distinct keys — the code computed one quantity and emitted it for several distinct claims (e.g. 1106.4128 `pc_example`==`phc_example`; 0907.1182 reused 1.2564), and another 11% produced exactly 0.0 (trivial branch). The model never learns these are distinct quantities because the blind repair feedback only says "did not reproduce" with per-key pass/fail and no structural diagnostic.

Constraints (user-imposed): improving execution budget is allowed; injecting author code/data/supplementary is NOT; model upgrade is NOT.

## Goal

Two levers, neither weakening anti-gaming invariants:

- **Lever 1 — Execution budget & deterministic steering:** give the generated code more wall-time and repair attempts, and steer it toward deterministic methods that converge in time.
- **Lever 2 — Anti-collapse critic:** a deterministic critic that flags distinct output keys sharing one value and feeds a blind-safe hint into the repair loop (feedback only — not scoring).

## Non-goals

- No tolerance widening, no author-code/data/supplementary injection, no model upgrade.
- Anti-collapse does NOT change scoring (the verifier already fails wrong values; collapse is a bug, not gaming). It does NOT flag zero (0.0 is ubiquitous and often legitimate — same rationale as the echo critic's zero exemption).
- No change to the echo critic, output contract, or executor isolation.

## Lever 1 — execution budget & deterministic steering

### Budget knob changes (chosen values)
The `repro bench run` argparse defaults drive bench behavior (`src/repro/cli.py` lines ~399-401). Change them, and align the `BenchConfig` and `VenvExecutor` defaults so the no-flag path is consistent:

| Knob | Location | Old | New |
|---|---|---|---|
| `--timeout` (per-attempt executor) | `cli.py` bench-run parser | 120.0 | **300.0** |
| `--max-iterations` (repair attempts) | `cli.py` bench-run parser | 5 | **7** |
| `--max-wall-time` (orchestrator loop budget) | `cli.py` bench-run parser | 900.0 | **2400.0** |
| `BenchConfig.timeout_s` | `bench.py` | 120.0 | **300.0** |
| `BenchConfig.max_iterations` | `bench.py` | 5 | **7** |
| `BenchConfig.max_wall_time_s` | `bench.py` | 900.0 | **2400.0** |
| `VenvExecutor.timeout_s` default | `executor.py` | 120.0 | **300.0** |

Rationale: 7 attempts × up to 300s ≈ 2100s, so the loop budget must rise to 2400s or it cuts the run short. The standalone `reproduce`/`verify`/`implement` CLI defaults (60s) are left unchanged — they are interactive single-paper tools, not the bench path.

### Deterministic steering (`implementer.py`, `IMPLEMENT_INSTRUCTIONS`)
- Replace "about 90 seconds" with "about 300 seconds (5 minutes)" to match the executor limit.
- Strengthen the existing analytic-vs-simulation sentence: stochastic Monte-Carlo converges slowly and risks timeout; prefer analytic or deterministic fixed-point / numerical solutions; if simulation is unavoidable, verify convergence before increasing size.

## Lever 2 — anti-collapse critic (feedback-only)

### New function (`src/repro/critic.py`)
```
def find_collapsed_outputs(produced: dict[str, float]) -> list[str]:
```
- Returns the sorted list of keys whose produced value equals (math.isclose, rel_tol 1e-9) the value of at least one OTHER key.
- Zero is exempt: a value of 0.0 never counts as a collapse (mirrors the echo critic's zero exemption; 0 is ubiquitous and often a legitimate result).
- Non-finite values (NaN/inf) are ignored (not collapses).
- Pure function, no dependencies, independently testable.

### Orchestrator wiring (`src/repro/orchestrator.py`)
- After a successful execution (`result.status == "ok"`), compute `collapsed = find_collapsed_outputs(result.produced)`.
- Append a blind-safe sentence to the repair feedback (do NOT override echo or normal feedback — append):
  > "These output keys hold identical values but are distinct quantities — compute each separately: <keys>."
- The append happens regardless of whether the iteration's primary feedback came from the echo branch or the normal `_build_repair_feedback` branch, so a collapse hint and an echo hint can coexist.
- Anti-collapse is NEVER passed to `verify(...)` and never affects `score`/`verdict`/`failure_class`.

### Blinding
The feedback names only output keys — no target values, tolerances, or error direction/margin. Invariant #1 holds. Pinned by a regression test.

## Verification

### Unit (no network; FakeClient)
- `critic.find_collapsed_outputs`: flags ≥2 distinct keys sharing a nonzero value; exempts 0.0; ignores NaN/inf; no flag when all values distinct; no flag for a single key.
- Orchestrator: when an attempt produces collapsed outputs, the next attempt's repair feedback contains the collapse sentence and the collapsed keys; collapse does not change the attempt's score/verdict (a paper with collapsed-but-one-correct values scores exactly as the verifier dictates).
- Blinding: the collapse feedback never contains target values/tolerances (regression test alongside `test_implementer_feedback.py` style).
- Budget: `VenvExecutor()` default `timeout_s == 300.0`; `BenchConfig()` defaults are 300/7/2400; the bench-run CLI parser defaults are 300/7/2400.

### Operational (optional, after merge — costly)
dev-70 re-run → `report_iter12.json` vs `report_iter11_definition.json`: did timeout attempts drop and execution-class final failures shrink? did the 13 collapse papers recover (distinct values, higher partial credit)? change in reproduced/acceptable/mean score; report cost. Note: timeout 300s + 7 iterations makes this re-run substantially slower/costlier than iter11.

## Anti-gaming invariants (unchanged)
1. Blinding — collapse feedback names keys only; budget changes touch no prompt values. Pinned by tests.
2. Echo critic — untouched (still scores echoed claims as failed). Anti-collapse is independent and feedback-only.
3. Output contract — untouched.
4. Executor isolation — untouched (only the wall-time limit value changes).
