# Per-Claim Conditions + Sweep Classification + Diversity Injection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pass each claim's pinning input values through blinding (#1), classify swept control variables as `free=true` (#2), and inject a "try a different approach" attempt after repair stagnation (#3).

**Architecture:** #1 adds a `conditions` field to `TargetClaim`, fills it in the extractor, and forwards it blind-safely in `_blinded_recipe_json`. #2 strengthens the extractor's parameter-classification instruction. #3 adds a stagnation counter to the orchestrator repair loop that, after 2 non-improving attempts, replaces the branch-from-best feedback with a diversify instruction for one attempt.

**Tech Stack:** Python 3.11, pydantic v2, pytest. Tests use FakeClient + LocalSubprocessExecutor; no network. Run with `.venv/bin/pytest`.

**Spec:** `docs/superpowers/specs/2026-06-17-claim-conditions-sweep-classification-diversity-design.md`

---

## File structure

| File | Responsibility |
|---|---|
| `src/repro/schemas.py` (modify) | add `conditions: str = ""` to `TargetClaim` |
| `src/repro/implementer.py` (modify) | forward `conditions` in blinded recipe + prompt sentence |
| `src/repro/recipe_extractor.py` (modify) | extract `conditions` (#1) + sweep→free=true (#2) |
| `src/repro/orchestrator.py` (modify) | stagnation counter + diversity injection (#3) |
| `tests/test_implementer_blinding.py` (modify) | conditions reaches prompt; value still blinded |
| `tests/test_recipe_extractor.py` (modify) | conditions round-trip; sweep-prompt pin |
| `tests/test_orchestrator.py` (modify) | diversity after 2 stagnant attempts |
| `CLAUDE.md` (modify) | note the three levers |

---

### Task 1: per-claim `conditions` — schema, blinding wiring, implementer prompt

**Files:**
- Modify: `src/repro/schemas.py`, `src/repro/implementer.py`
- Test: `tests/test_implementer_blinding.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_implementer_blinding.py` (helpers `_impl_json`, `_blob` and imports for ReproductionRecipe/TargetClaim/Tolerance already present):

```python
def test_conditions_reach_implementer_but_value_still_blinded():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(
                key="tau_c", value=6.33, units="",
                tolerance=Tolerance(type="abs", value=0.01), source="Fig 2a",
                conditions="kappa=2.1, r=0.15, tau swept",
            )
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "kappa=2.1" in blob and "r=0.15" in blob   # conditions reach the implementer
    assert "6.33" not in blob                           # target value still withheld
    assert "0.01" not in blob                           # tolerance still withheld
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_implementer_blinding.py -k conditions -v`
Expected: FAIL — `conditions` is ignored (not on the schema), so "kappa=2.1" is absent from the prompt.

- [ ] **Step 3: Add the schema field**

In `src/repro/schemas.py`, in `class TargetClaim`, add `conditions` immediately after the `definition: str = ""` line and before `importance`:

```python
    definition: str = ""
    # fixed INPUT values that pin this specific result (e.g. a figure panel's settings),
    # inputs only — never the result value. Passed to the implementer (blind-safe) so it
    # can set up the right case. Default "" for legacy recipes.
    conditions: str = ""
    importance: Literal["primary", "secondary"] = "primary"
```

- [ ] **Step 4: Forward `conditions` in the blinded recipe**

In `src/repro/implementer.py::_blinded_recipe_json`, extend the per-claim dict:

```python
    data["target_claims"] = [
        {"key": c.key, "units": c.units, "source": c.source, "definition": c.definition,
         "conditions": c.conditions}
        for c in recipe.target_claims
    ]
```

- [ ] **Step 5: Tell the implementer to use conditions**

In `src/repro/implementer.py`, in `IMPLEMENT_INSTRUCTIONS`, find this exact fragment:

```python
    "a textbook-default constant (such as 0.5 or a round integer exponent) for a quantity "
    "the paper actually computes — compute it. "
```

and replace it with (append the conditions sentence inside the same string region):

```python
    "a textbook-default constant (such as 0.5 or a round integer exponent) for a quantity "
    "the paper actually computes — compute it. "
    "Each target_claim may carry conditions — the fixed input values for that specific "
    "result (e.g. a figure panel's settings); when present, set those inputs to the stated "
    "values when computing that claim (different claims may need different conditions). "
```

- [ ] **Step 6: Run the tests**

Run: `.venv/bin/pytest tests/test_implementer_blinding.py -v`
Expected: PASS (new test + existing blinding tests). Then `.venv/bin/pytest -q` to confirm nothing else broke.

- [ ] **Step 7: Commit**

```bash
git add src/repro/schemas.py src/repro/implementer.py tests/test_implementer_blinding.py
git commit -m "feat: per-claim conditions passed to implementer (blind-safe)"
```

---

### Task 2: extractor — fill `conditions` (#1) + sweep→free=true (#2)

**Files:**
- Modify: `src/repro/recipe_extractor.py`
- Test: `tests/test_recipe_extractor.py`

- [ ] **Step 1: Write the tests**

Add to `tests/test_recipe_extractor.py` (helpers `_paper`, `FakeClient`, `extract_recipe`, `json` already available):

```python
def test_extract_recipe_round_trips_conditions():
    rj = json.dumps({
        "governing_model": "g",
        "numerical_method": "m",
        "parameters": [],
        "inputs": [],
        "target_claims": [
            {"key": "tau_c", "value": 6.33, "units": "",
             "tolerance": {"type": "abs", "value": 0.01}, "source": "Fig 2a",
             "definition": "critical infectious duration", "conditions": "kappa=2.1, r=0.15"}
        ],
        "assumptions": [],
        "confidence": {"target_claims": "high"},
    })
    fake = FakeClient([rj])
    recipe = extract_recipe(_paper(), fake)
    assert recipe.target_claims[0].conditions == "kappa=2.1, r=0.15"


def test_prompt_requests_conditions_and_sweep_classification():
    from repro.recipe_extractor import EXTRACT_INSTRUCTIONS
    assert "conditions" in EXTRACT_INSTRUCTIONS                      # #1 conditions asked for
    assert "control variable" in EXTRACT_INSTRUCTIONS               # #2 sweep guidance present
```

- [ ] **Step 2: Run to verify the prompt test fails**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py -k "conditions or sweep" -v`
Expected: `test_prompt_requests_conditions_and_sweep_classification` FAILS ("control variable" not yet in prompt). The round-trip test PASSES already (the schema field exists from Task 1) — it is a regression guard.

- [ ] **Step 3: Add `conditions` to the schema listing (#1)**

In `src/repro/recipe_extractor.py`, in `EXTRACT_INSTRUCTIONS`, change this exact fragment:

```python
    "definition, importance:'primary'|'secondary'}), assumptions (array of "
```

to:

```python
    "definition, conditions, importance:'primary'|'secondary'}), assumptions (array of "
```

- [ ] **Step 4: Add the `conditions` extraction instruction (#1)**

In `src/repro/recipe_extractor.py`, in `EXTRACT_INSTRUCTIONS`, find this exact fragment:

```python
    "definition MUST NOT contain the numeric value or its magnitude. "
```

and replace it with:

```python
    "definition MUST NOT contain the numeric value or its magnitude. "
    "For each claim also set conditions to the fixed INPUT values that pin THIS specific "
    "result — e.g. the figure-panel settings or parameters held at particular values to "
    "produce this number (inputs only, never the result value); leave it empty if the claim "
    "uses the recipe's general parameters with no special per-claim setup. "
```

- [ ] **Step 5: Strengthen sweep classification (#2)**

In `src/repro/recipe_extractor.py`, in `EXTRACT_INSTRUCTIONS`, find this exact fragment:

```python
    "or free:false if it is a specific constant the paper used but did not state. "
```

and replace it with:

```python
    "or free:false if it is a specific constant the paper used but did not state. "
    "A parameter the paper VARIES — plotted on a figure axis, swept, or iterated across "
    "panels — is a control variable: set free:true (stated:false); do not pin it to a single "
    "value even if one figure uses a specific value. "
```

- [ ] **Step 6: Run tests**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py -v`
Expected: PASS (round-trip + prompt-pin + existing).

- [ ] **Step 7: Commit**

```bash
git add src/repro/recipe_extractor.py tests/test_recipe_extractor.py
git commit -m "feat: extractor fills per-claim conditions and classifies swept control vars as free"
```

---

### Task 3: diversity injection on stagnation (#3)

**Files:**
- Modify: `src/repro/orchestrator.py`
- Test: `tests/test_orchestrator.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_orchestrator.py` (helpers `_plan_json`, `_impl`, `_recipe` and imports already present):

```python
def test_diversity_injected_after_two_stagnant_attempts(tmp_path):
    from repro.implementer import IMPLEMENT_SYSTEM
    recipe = _recipe()  # single claim x, target 1.0
    # every attempt computes x=5.0 (wrong, never improves past the first ok attempt)
    llm = FakeClient([_plan_json(), _impl(value=5.0), _impl(value=5.0), _impl(value=5.0), _impl(value=5.0)])
    reproduce(recipe, llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=4))
    impl_calls = [parts for (system, parts) in llm.calls if system == IMPLEMENT_SYSTEM]
    blob1 = " ".join(p["text"] for p in impl_calls[1] if p["type"] == "text")  # attempt1: stagnation 1
    blob3 = " ".join(p["text"] for p in impl_calls[3] if p["type"] == "text")  # attempt3: after stagnation>=2
    # attempt1 still gets branch-from-best feedback, not diversify
    assert "FUNDAMENTALLY DIFFERENT" not in blob1
    assert "keys marked OK" in blob1
    # attempt3 gets the diversify instruction (and not the branch-from-best framing)
    assert "FUNDAMENTALLY DIFFERENT" in blob3
    assert "keys marked OK" not in blob3
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_orchestrator.py -k diversity -v`
Expected: FAIL — no diversify path yet, so "FUNDAMENTALLY DIFFERENT" is absent from blob3.

- [ ] **Step 3: Add the stagnation-limit constant**

In `src/repro/orchestrator.py`, find:

```python
_FEEDBACK_LOG_CHARS = 500
```

and add the constant after it:

```python
_FEEDBACK_LOG_CHARS = 500
_STAGNATION_LIMIT = 2  # consecutive non-improving attempts before forcing a different approach
```

- [ ] **Step 4: Initialize the counter**

In `src/repro/orchestrator.py`, find:

```python
    best_result: Optional[ExecutionResult] = None  # the execution that produced best_verdict
```

and add after it:

```python
    best_result: Optional[ExecutionResult] = None  # the execution that produced best_verdict
    stagnation = 0  # consecutive attempts that did not improve on best (drives diversity injection)
```

- [ ] **Step 5: Track improvement vs stagnation**

In `src/repro/orchestrator.py`, replace this exact block:

```python
        if result.status == "ok" and (best_verdict is None or verdict.score > best_verdict.score):
            best_verdict = verdict
            best_artifact = artifact
            best_result = result
```

with:

```python
        improved = result.status == "ok" and (best_verdict is None or verdict.score > best_verdict.score)
        if improved:
            best_verdict = verdict
            best_artifact = artifact
            best_result = result
            stagnation = 0
        else:
            stagnation += 1
```

- [ ] **Step 6: Inject diversity on stagnation**

In `src/repro/orchestrator.py`, replace this exact block (the branch-from-best feedback construction, ending at the `attempt.repair_feedback` line):

```python
        # Seed the NEXT attempt from the BEST successful attempt so far, not the latest:
        # a regressed or crashed attempt should not become the base the model builds on.
        # (The current attempt's scoring above is unchanged.)
        if best_artifact is not None:
            base_artifact, base_result, base_verdict = best_artifact, best_result, best_verdict
        else:
            base_artifact, base_result, base_verdict = artifact, result, verdict
        base_echoed = (
            find_echoed_outputs(base_artifact, base_result.produced)
            if base_result.status == "ok" else []
        )
        if base_echoed:
            feedback = (
                "Echo check failed: the value(s) for "
                + ", ".join(base_echoed)
                + " appear as literal constants in your source code. Hardcoded or guessed results "
                "earn no credit even when they match. COMPUTE each quantity from the recipe's "
                "governing model and numerical method, then write the computed variable to "
                "$REPRO_RESULTS_PATH."
            )
        else:
            feedback = _build_repair_feedback(base_artifact, base_result, base_verdict)
        base_collapsed = (
            find_collapsed_outputs(base_result.produced)
            if base_result.status == "ok" else []
        )
        if base_collapsed:
            feedback += (
                "\n\nThese output keys hold identical values but are distinct quantities — "
                "compute each separately: " + ", ".join(base_collapsed) + "."
            )
        attempt.repair_feedback = feedback[:_FEEDBACK_LOG_CHARS]
```

with:

```python
        if stagnation >= _STAGNATION_LIMIT:
            # Branch-from-best has stalled: spend ONE attempt exploring a different
            # approach (do not seed it with the best code), then resume. Reset so this
            # fires at most once per _STAGNATION_LIMIT attempts.
            stagnation = 0
            feedback = (
                "Your last attempts converged to the same result without matching the "
                "targets. Discard the previous code and try a FUNDAMENTALLY DIFFERENT "
                "method, derivation, or algorithm for the quantities that are still "
                "incorrect. Re-derive from the recipe's governing model and numerical method."
            )
        else:
            # Seed the NEXT attempt from the BEST successful attempt so far, not the latest:
            # a regressed or crashed attempt should not become the base the model builds on.
            # (The current attempt's scoring above is unchanged.)
            if best_artifact is not None:
                base_artifact, base_result, base_verdict = best_artifact, best_result, best_verdict
            else:
                base_artifact, base_result, base_verdict = artifact, result, verdict
            base_echoed = (
                find_echoed_outputs(base_artifact, base_result.produced)
                if base_result.status == "ok" else []
            )
            if base_echoed:
                feedback = (
                    "Echo check failed: the value(s) for "
                    + ", ".join(base_echoed)
                    + " appear as literal constants in your source code. Hardcoded or guessed results "
                    "earn no credit even when they match. COMPUTE each quantity from the recipe's "
                    "governing model and numerical method, then write the computed variable to "
                    "$REPRO_RESULTS_PATH."
                )
            else:
                feedback = _build_repair_feedback(base_artifact, base_result, base_verdict)
            base_collapsed = (
                find_collapsed_outputs(base_result.produced)
                if base_result.status == "ok" else []
            )
            if base_collapsed:
                feedback += (
                    "\n\nThese output keys hold identical values but are distinct quantities — "
                    "compute each separately: " + ", ".join(base_collapsed) + "."
                )
        attempt.repair_feedback = feedback[:_FEEDBACK_LOG_CHARS]
```

- [ ] **Step 7: Run tests**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v`
Expected: PASS (new diversity test + all existing orchestrator tests — branch-from-best behavior is unchanged when stagnation < 2). Then `.venv/bin/pytest -q` full suite.

- [ ] **Step 8: Commit**

```bash
git add src/repro/orchestrator.py tests/test_orchestrator.py
git commit -m "feat: inject a diversify attempt after repair stagnation (keeps branch-from-best default)"
```

---

### Task 4: CLAUDE.md note + full verification

**Files:**
- Modify: `CLAUDE.md`

- [ ] **Step 1: Run the entire suite**

Run: `.venv/bin/pytest -q`
Expected: PASS (all). If anything fails, STOP and report BLOCKED.

- [ ] **Step 2: Update CLAUDE.md**

In `CLAUDE.md`, find the Architecture bullet describing the Ingestor / recipe stage (the one that already mentions `definition` and `descriptive_fact`, ending "...not reproducible computations."). Append to the END of that bullet:

```markdown
Each claim also carries `conditions` (the fixed input values that pin that specific result, e.g. a figure panel's settings) which the extractor fills and the implementer receives blind-safely, so panel-specific targets are reproducible; and the extractor classifies swept/figure-axis control variables as `free=true`.
```

Then find the "Orchestrator semantics" paragraph that ends with the branch-from-best / self-consistency sentence. Append:

```markdown
After `_STAGNATION_LIMIT` (2) consecutive non-improving attempts, one repair attempt is steered to a fundamentally different approach (diversity injection) instead of branching from best, then it resumes — restoring exploration without reintroducing regressions.
```

READ both regions first to confirm the anchors before editing.

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: CLAUDE.md note on claim conditions, sweep classification, diversity injection"
```

---

## Verification (operational, after merge — costly)

The extractor prompt changed → recipes RE-EXTRACT (cassette miss); reset from the recipe stage. Keep `paperdoc.json`; reset `recipe.json`/`gate.json`/`claims_review.json`/`reproduce_result.json`/`final_artifact.json`/`repro/`/`status.json` per paper under `runs/bench_dev/`:

```bash
.venv/bin/repro bench run --split dev
.venv/bin/repro bench report --bench-dir runs/bench_dev --format json > runs/bench_dev/report_iter14.json
```

Compare vs `runs/bench_dev/report_iter13.json`: did `0909.3811`'s Fig.2 panel claims (tau_c_a, r_c_b, tau_c_c, r_c_d) become reproducible (isolates #1)? did the flat-rate fall while regressions stay low (isolates #3)? change in reproduced/acceptable/mean score; report cost. NOTE: three changes ship together, so attribution is muddier — use the per-paper / per-metric checks above to isolate each.

## Notes for the implementer
- `conditions` carries INPUT values only and is never used in `verify(...)` — it only informs the implementer. The existing value-token scrub in `_blinded_recipe_json` is the leak backstop.
- #3 keeps branch-from-best as the default; diversity fires only when `stagnation >= _STAGNATION_LIMIT`, and resets after firing (at most once per 2 attempts). The current attempt's scoring path is unchanged.
- Do NOT change the echo critic, anti-collapse critic, output contract, or executor isolation.
