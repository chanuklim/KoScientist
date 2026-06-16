# Branch-from-Best Repair + Self-Consistency Nudge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the repair loop build each next attempt from the best successful attempt so far (not the latest, which may have regressed) and keep the keys already passing; plus nudge the implementer to sanity-check results and not substitute textbook-default constants.

**Architecture:** In `orchestrator.reproduce`, scoring of the current attempt is unchanged; only the feedback that seeds the NEXT attempt is now built from the best-so-far ok attempt. `_build_repair_feedback`'s ok-branch tells the model to keep OK keys and fix only INCORRECT ones. One sentence is added to the implementer prompt for self-consistency + anti-default.

**Tech Stack:** Python 3.11, pydantic v2, pytest. Tests use FakeClient + LocalSubprocessExecutor; no network. Run with `.venv/bin/pytest`.

**Spec:** `docs/superpowers/specs/2026-06-16-branch-from-best-repair-and-self-consistency-design.md`

---

## File structure

| File | Responsibility |
|---|---|
| `src/repro/orchestrator.py` (modify) | track `best_result`; build repair feedback from best-so-far; keep-OK framing |
| `src/repro/implementer.py` (modify) | self-consistency + anti-default prompt sentence |
| `tests/test_orchestrator.py` (modify) | branch-from-best behavior + blinding |
| `tests/test_implementer.py` (modify) | prompt regression pin |
| `CLAUDE.md` (modify) | note both levers |

---

### Task 1: branch-from-best repair

**Files:**
- Modify: `src/repro/orchestrator.py`
- Test: `tests/test_orchestrator.py`

- [ ] **Step 1: Write the failing test**

In `tests/test_orchestrator.py`, add this helper and test (the file already imports `json`, `sys`, `FakeClient`, `reproduce`, `Budget`, `ReproductionRecipe`, `TargetClaim`, `Tolerance`, `LocalSubprocessExecutor`, and defines `_plan_json`):

```python
def _impl_two(xval, yval, marker):
    # values are COMPUTED (sum of halves) so the echo critic does not flag them
    body = (
        "import json, os\n"
        f"# {marker}\n"
        f"x = {xval/2!r} + {xval/2!r}\n"
        f"y = {yval/2!r} + {yval/2!r}\n"
        "open(os.environ['REPRO_RESULTS_PATH'],'w').write(json.dumps({'x': x, 'y': y}))\n"
    )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})


def test_repair_branches_from_best_not_latest(tmp_path):
    from repro.implementer import IMPLEMENT_SYSTEM
    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[
            TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01)),
            TargetClaim(key="y", value=2.0, tolerance=Tolerance(type="abs", value=0.01)),
        ],
    )
    llm = FakeClient([
        _plan_json(),
        _impl_two(1.0, 5.0, "BEST_MARKER"),       # attempt0: x OK, y INCORRECT -> score 0.5 (best)
        _impl_two(7.0, 9.0, "REGRESSED_MARKER"),  # attempt1: both wrong -> score 0.0 (regression)
        _impl_two(7.0, 9.0, "ATT2_MARKER"),       # attempt2: consumed; its PROMPT is inspected
    ])
    reproduce(recipe, llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=3))
    impl_calls = [parts for (system, parts) in llm.calls if system == IMPLEMENT_SYSTEM]
    blob = " ".join(p["text"] for p in impl_calls[2] if p["type"] == "text")  # attempt2's prompt
    assert "BEST_MARKER" in blob            # feedback shows the BEST attempt's code (attempt0)
    assert "REGRESSED_MARKER" not in blob   # NOT the latest (regressed attempt1)
    assert "keys marked OK" in blob         # keep-OK framing present
    assert "2.0" not in blob                # blinding: y's withheld target never appears
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_orchestrator.py -k branches_from_best -v`
Expected: FAIL — currently the feedback is built from the latest (attempt1), so `REGRESSED_MARKER` is present and `BEST_MARKER`/`keys marked OK` are absent.

- [ ] **Step 3: Track `best_result`**

In `src/repro/orchestrator.py`, find the best-tracking declarations:

```python
    best_verdict: Optional[Verdict] = None  # best among attempts that actually ran
    best_artifact: Optional[CodeArtifact] = None  # the artifact that produced best_verdict
```

Add a `best_result` line after them:

```python
    best_verdict: Optional[Verdict] = None  # best among attempts that actually ran
    best_artifact: Optional[CodeArtifact] = None  # the artifact that produced best_verdict
    best_result: Optional[ExecutionResult] = None  # the execution that produced best_verdict
```

And in the best-update block, set it too. Change:

```python
        if result.status == "ok" and (best_verdict is None or verdict.score > best_verdict.score):
            best_verdict = verdict
            best_artifact = artifact
```

to:

```python
        if result.status == "ok" and (best_verdict is None or verdict.score > best_verdict.score):
            best_verdict = verdict
            best_artifact = artifact
            best_result = result
```

- [ ] **Step 4: Build feedback from the best-so-far attempt**

In `src/repro/orchestrator.py`, replace this exact block (the feedback construction):

```python
        if echoed:
            feedback = (
                "Echo check failed: the value(s) for "
                + ", ".join(echoed)
                + " appear as literal constants in your source code. Hardcoded or guessed results "
                "earn no credit even when they match. COMPUTE each quantity from the recipe's "
                "governing model and numerical method, then write the computed variable to "
                "$REPRO_RESULTS_PATH."
            )
        else:
            feedback = _build_repair_feedback(artifact, result, verdict)
        collapsed = find_collapsed_outputs(result.produced) if result.status == "ok" else []
        if collapsed:
            feedback += (
                "\n\nThese output keys hold identical values but are distinct quantities — "
                "compute each separately: " + ", ".join(collapsed) + "."
            )
        attempt.repair_feedback = feedback[:_FEEDBACK_LOG_CHARS]
```

with (build feedback from the BEST successful attempt so far; scoring above is untouched):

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

- [ ] **Step 5: Add the keep-OK framing to `_build_repair_feedback`**

In `src/repro/orchestrator.py`, in `_build_repair_feedback`, replace the ok-branch `diag` block:

```python
        diag = (
            "\n\nIt ran, but some outputs did not match the withheld reference values within tolerance:\n"
            + "\n".join(rows)
            + "\nThe reference values are withheld for blind verification. Do not guess or tune "
            "numbers — re-derive the computation from the recipe's governing model and numerical method."
        )
```

with:

```python
        diag = (
            "\n\nThis is your best attempt so far. It ran, but some outputs did not match the "
            "withheld reference values within tolerance:\n"
            + "\n".join(rows)
            + "\nKeep the computation for the keys marked OK unchanged; change only the keys marked "
            "INCORRECT. The reference values are withheld for blind verification. Do not guess or tune "
            "numbers — re-derive the incorrect computations from the recipe's governing model and "
            "numerical method."
        )
```

- [ ] **Step 6: Run tests**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v`
Expected: PASS (new test + all existing orchestrator tests — FakeClient returns queued responses, so only feedback content changed, not outcomes).

- [ ] **Step 7: Commit**

```bash
git add src/repro/orchestrator.py tests/test_orchestrator.py
git commit -m "feat: repair branches from best attempt, keep passing keys (blind-safe)"
```

---

### Task 2: implementer self-consistency + anti-default nudge

**Files:**
- Modify: `src/repro/implementer.py`
- Test: `tests/test_implementer.py`

- [ ] **Step 1: Write the failing test**

In `tests/test_implementer.py`, add:

```python
def test_implement_instructions_self_consistency_and_anti_default():
    from repro.implementer import IMPLEMENT_INSTRUCTIONS
    assert "physically sensible" in IMPLEMENT_INSTRUCTIONS
    assert "[0, 1]" in IMPLEMENT_INSTRUCTIONS
    assert "textbook-default" in IMPLEMENT_INSTRUCTIONS
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_implementer.py -k self_consistency -v`
Expected: FAIL (phrases not present).

- [ ] **Step 3: Add the prompt sentence**

In `src/repro/implementer.py`, in `IMPLEMENT_INSTRUCTIONS`, find this exact fragment:

```python
    "The expected numeric results are withheld for blind verification — you are NOT "
    "given them and must COMPUTE each value from the governing model and numerical "
    "method. Never guess or hardcode result values. "
```

and replace it with (append the new sentence inside the same string region):

```python
    "The expected numeric results are withheld for blind verification — you are NOT "
    "given them and must COMPUTE each value from the governing model and numerical "
    "method. Never guess or hardcode result values. "
    "Before writing each result, sanity-check it: every value must be finite and in a "
    "physically sensible range and sign (e.g. probabilities and fractions in [0, 1]; a "
    "reported positive exponent stays positive); a non-finite, diverging, or "
    "degenerate-zero result means the method is wrong — re-derive it. Do not substitute "
    "a textbook-default constant (such as 0.5 or a round integer exponent) for a quantity "
    "the paper actually computes — compute it. "
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_implementer.py -v`
Expected: PASS (new + existing). Then `.venv/bin/pytest tests/test_implementer_blinding.py -q` (blinding still green).

- [ ] **Step 5: Commit**

```bash
git add src/repro/implementer.py tests/test_implementer.py
git commit -m "feat: implementer self-consistency + anti-default-constant nudge"
```

---

### Task 3: CLAUDE.md note + full verification

**Files:**
- Modify: `CLAUDE.md`

- [ ] **Step 1: Run the entire suite**

Run: `.venv/bin/pytest -q`
Expected: PASS (all). If anything fails, STOP and report BLOCKED.

- [ ] **Step 2: Update CLAUDE.md**

In `CLAUDE.md`, find the "Orchestrator semantics" section (it has a paragraph starting "`reproduce()` never raises on bad LLM output..."). Append this sentence to the END of that paragraph:

```markdown
Repair feedback is built from the BEST successful attempt so far (not the latest), and tells the model to keep the keys already marked OK and fix only the INCORRECT ones — so a regressed or crashed attempt never seeds the next one; scoring still reflects each current attempt. The implementer is also nudged to sanity-check results (finite, physically sensible range/sign) and not substitute textbook-default constants.
```

If that exact anchor paragraph is not found, append the sentence as a new line at the end of the "Orchestrator semantics" section. READ the section first to confirm placement.

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: CLAUDE.md note on branch-from-best repair + self-consistency nudge"
```

---

## Verification (operational, after merge — costly)

dev-70 re-run. The implementer prompt + repair feedback changed → reproduce re-runs (cassette miss); recipe stage unchanged so recipes replay free. Keep `paperdoc.json`/`recipe.json`/`gate.json`/`claims_review.json`; reset `reproduce_result.json`/`final_artifact.json`/`repro/`/`status.json` per paper under `runs/bench_dev/`:

```bash
.venv/bin/repro bench run --split dev
.venv/bin/repro bench report --bench-dir runs/bench_dev --format json > runs/bench_dev/report_iter13.json
```

Compare vs `report_iter11_definition.json` / `report_iter12.json`: did the regression rate (papers ending below best) and flat rate fall? did any of the ~6 near-miss papers (cond-mat_0205009, _0202208, _9904419, _0412448, _0107420, _9903108) flip to acceptable? change in reproduced/acceptable/mean score; report cost.

## Notes for the implementer
- The current attempt's scoring (`echoed`/`verify`/`_classify`) must stay on the CURRENT attempt — only the feedback that seeds the NEXT attempt is built from the best. Do not pass `base_echoed` to `verify(...)`.
- When no attempt has run ok yet, the base falls back to the latest attempt so a crash can still be fixed (covered by existing crash-repair tests).
- Do NOT change the echo critic, anti-collapse critic, output contract, or executor isolation.
