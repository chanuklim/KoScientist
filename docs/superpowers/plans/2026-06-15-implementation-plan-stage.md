# Implementation Plan Stage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a PaperCoder-style planning step (`make_plan`) that produces a blind, value-free implementation plan from the recipe, inject it into the implementer, and have the orchestrator generate it once per paper to reduce numeric_mismatch.

**Architecture:** New `planner.py` builds an `ImplementationPlan` from the SAME blinded recipe the implementer sees (so no target values leak). `implement_recipe` gains an optional `plan=` that it injects into the prompt. `reproduce()` calls `make_plan` once before the repair loop and reuses the plan across attempts, falling back to `plan=None` if planning fails.

**Tech Stack:** Python 3.11, pydantic v2, pytest. Tests use `FakeClient`; no network. Run with `.venv/bin/pytest`.

**Spec:** `docs/superpowers/specs/2026-06-15-implementation-plan-stage-design.md`

---

## File structure

| File | Responsibility |
|---|---|
| `src/repro/planner.py` (create) | `ImplementationPlan` model + `make_plan(recipe, llm)`; reuses `implementer._blinded_recipe_json` for value-free input |
| `src/repro/implementer.py` (modify) | `implement_recipe(..., plan=None)` injects the plan into the prompt |
| `src/repro/orchestrator.py` (modify) | generate plan once before the loop; pass to every `implement_recipe`; fall back to None on failure |
| `tests/test_planner.py` (create) | make_plan parsing + blindness (no target value in prompt) |
| `tests/test_implementer.py` (modify) | plan injected into prompt; blinding preserved |
| `tests/test_orchestrator.py` (modify) | plan generated once, reused; None fallback |

---

### Task 1: `planner.py` — blind ImplementationPlan

**Files:**
- Create: `src/repro/planner.py`
- Test: `tests/test_planner.py` (create)

- [ ] **Step 1: Write the failing tests**

Create `tests/test_planner.py`:

```python
import json

from repro.planner import ImplementationPlan, make_plan
from repro.llm import FakeClient
from repro.schemas import ReproductionRecipe, TargetClaim, Tolerance


def _plan_json():
    return json.dumps({
        "approach": "map the generating-function model to a fixed-point iteration",
        "steps": ["build degree distribution", "iterate u = G1(u) to convergence", "compute S = 1 - G0(u)"],
        "pitfalls": ["use a tight convergence tolerance", "average over enough realizations"],
    })


def _recipe():
    return ReproductionRecipe(
        governing_model="generating functions for percolation",
        numerical_method="fixed-point iteration",
        target_claims=[TargetClaim(key="qc", value=0.7317, units="",
                                   tolerance=Tolerance(type="abs", value=0.01), source="Fig 2")],
    )


def test_make_plan_parses_implementation_plan():
    fake = FakeClient([_plan_json()])
    plan = make_plan(_recipe(), fake)
    assert isinstance(plan, ImplementationPlan)
    assert "fixed-point" in plan.approach
    assert len(plan.steps) == 3 and len(plan.pitfalls) == 2


def test_make_plan_input_is_blinded_no_target_value():
    fake = FakeClient([_plan_json()])
    make_plan(_recipe(), fake)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "qc" in blob and "Fig 2" in blob   # key/source are passed
    assert "0.7317" not in blob                # the target value is never shown to the planner
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_planner.py -v`
Expected: FAIL (module `repro.planner` does not exist).

- [ ] **Step 3: Implement `src/repro/planner.py`**

```python
from __future__ import annotations

from pydantic import BaseModel, Field

from .implementer import _blinded_recipe_json
from .llm import LLMClient, complete_model
from .schemas import ReproductionRecipe

PLAN_SYSTEM = (
    "You plan how to implement a paper's reproduction in code, BEFORE writing any "
    "code. Produce a concrete, method-level plan: how the governing model maps to a "
    "numerical method, the ordered implementation steps, and likely pitfalls "
    "(boundary conditions, convergence tolerance, number of realizations, units, "
    "discretization). The expected numeric results are withheld — plan the METHOD, "
    "never guess result values. Reply with a single JSON object and nothing else."
)

PLAN_INSTRUCTIONS = (
    "Produce a JSON object with keys: approach (string: how the governing model and "
    "numerical method translate into an algorithm), steps (array of strings, the "
    "ordered implementation steps), pitfalls (array of strings: concrete mistakes to "
    "avoid for numerical correctness). Output JSON only.\n\nRECIPE JSON:\n"
)


class ImplementationPlan(BaseModel):
    approach: str
    steps: list[str] = Field(default_factory=list)
    pitfalls: list[str] = Field(default_factory=list)


def make_plan(recipe: ReproductionRecipe, llm: LLMClient) -> ImplementationPlan:
    """A blind, method-level implementation plan. Built from the same blinded recipe
    the implementer sees (target values/tolerances withheld), so the plan can be
    shown to the implementer without breaking blind verification."""
    text = PLAN_INSTRUCTIONS + _blinded_recipe_json(recipe)
    user_parts = [{"type": "text", "text": text}]
    return complete_model(llm, PLAN_SYSTEM, user_parts, ImplementationPlan)
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_planner.py -v`
Expected: PASS (2).

- [ ] **Step 5: Commit**

```bash
git add src/repro/planner.py tests/test_planner.py
git commit -m "feat: planner.make_plan — blind implementation plan from recipe"
```

---

### Task 2: implementer injects the plan

**Files:**
- Modify: `src/repro/implementer.py`
- Test: `tests/test_implementer.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_implementer.py`:

```python
def test_implement_injects_plan_without_leaking_values():
    import json
    from repro.implementer import implement_recipe
    from repro.planner import ImplementationPlan
    from repro.llm import FakeClient
    from repro.schemas import ReproductionRecipe, TargetClaim, Tolerance

    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[TargetClaim(key="qc", value=0.7317,
                                   tolerance=Tolerance(type="abs", value=0.01), source="Fig 2")],
    )
    plan = ImplementationPlan(approach="PLAN_APPROACH_MARKER",
                              steps=["STEP_MARKER"], pitfalls=["PITFALL_MARKER"])
    impl = json.dumps({"files": {"main.py": "pass"}, "entrypoint": "python main.py", "deps": [], "gpu": False})
    fake = FakeClient([impl])
    implement_recipe(recipe, fake, plan=plan)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "PLAN_APPROACH_MARKER" in blob and "STEP_MARKER" in blob and "PITFALL_MARKER" in blob
    assert "0.7317" not in blob  # plan injection must not reintroduce the target value
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_implementer.py -k inject -v`
Expected: FAIL (`implement_recipe` has no `plan` kwarg).

- [ ] **Step 3: Implement**

In `src/repro/implementer.py`, change the `implement_recipe` signature and inject the plan. Replace:

```python
def implement_recipe(recipe: ReproductionRecipe, llm: LLMClient, *, feedback: str | None = None) -> CodeArtifact:
    output_keys = [c.key for c in recipe.target_claims]
    keys_text = ", ".join(output_keys) or "(no target claims)"
    instructions = IMPLEMENT_INSTRUCTIONS.replace("__KEYS__", keys_text)
    text = instructions + _blinded_recipe_json(recipe)
    if feedback:
        text += "\n\nPREVIOUS ATTEMPT FEEDBACK (fix these issues):\n" + feedback
    user_parts = [{"type": "text", "text": text}]
```

with:

```python
def implement_recipe(recipe: ReproductionRecipe, llm: LLMClient, *,
                     feedback: str | None = None, plan=None) -> CodeArtifact:
    output_keys = [c.key for c in recipe.target_claims]
    keys_text = ", ".join(output_keys) or "(no target claims)"
    instructions = IMPLEMENT_INSTRUCTIONS.replace("__KEYS__", keys_text)
    text = instructions + _blinded_recipe_json(recipe)
    if plan is not None:
        text += (
            "\n\nIMPLEMENTATION PLAN (follow it):\nApproach: " + plan.approach
            + "\nSteps:\n" + "\n".join(f"- {s}" for s in plan.steps)
            + "\nPitfalls to avoid:\n" + "\n".join(f"- {p}" for p in plan.pitfalls)
        )
    if feedback:
        text += "\n\nPREVIOUS ATTEMPT FEEDBACK (fix these issues):\n" + feedback
    user_parts = [{"type": "text", "text": text}]
```

(The rest of the function — `complete_model` + `CodeArtifact(...)` — is unchanged. Do not import `ImplementationPlan` to avoid a circular import: `plan` is duck-typed via its `.approach`/`.steps`/`.pitfalls` attributes.)

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_implementer.py -v`
Expected: PASS (existing + new).

- [ ] **Step 5: Commit**

```bash
git add src/repro/implementer.py tests/test_implementer.py
git commit -m "feat: implement_recipe accepts an implementation plan"
```

---

### Task 3: orchestrator generates the plan once and reuses it

**Files:**
- Modify: `src/repro/orchestrator.py`
- Test: `tests/test_orchestrator.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_orchestrator.py` (it imports `reproduce`, `FakeClient`, schema types, `LocalSubprocessExecutor`, and has `_recipe()` and `_impl(value=...)` helpers):

```python
def _plan_json():
    import json as _j
    return _j.dumps({"approach": "a", "steps": ["s"], "pitfalls": ["p"]})


def test_reproduce_generates_plan_once_and_succeeds(tmp_path):
    # responses: plan, then implement (computes 1.0). The plan is one LLM call,
    # consumed before the first implement.
    llm = FakeClient([_plan_json(), _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    # exactly 2 calls: 1 plan + 1 implement (no extra plan calls across the loop)
    assert len(llm.calls) == 2


def test_reproduce_reuses_plan_across_repair_attempts(tmp_path):
    # plan, then two implement attempts (wrong, then right) — plan generated ONCE
    llm = FakeClient([_plan_json(), _impl(value=2.0), _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.iterations_used == 2
    assert len(llm.calls) == 3  # 1 plan + 2 implements


def test_reproduce_falls_back_when_plan_invalid(tmp_path):
    # plan response is malformed (and its retry) -> plan=None fallback, still implements
    llm = FakeClient(["not a plan", "still not", _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_orchestrator.py -k "plan" -v`
Expected: FAIL (no plan call — the first FakeClient response, the plan JSON, would be consumed by `implement_recipe` and mis-parsed).

- [ ] **Step 3: Implement**

In `src/repro/orchestrator.py`:

(a) Add import near the top with the other `.` imports:

```python
from .planner import make_plan
```

(b) In `reproduce()`, after `start = monotonic()` and BEFORE the `for i in range(budget.max_iterations):` loop, generate the plan once:

```python
    # One blind, method-level plan, reused across repair attempts. Planning failure
    # is non-fatal: fall back to plan=None (the pre-plan code path).
    try:
        plan = make_plan(recipe, llm)
    except ValidationError:
        plan = None
```

(c) Change the implement call inside the loop from:

```python
            artifact = implement_recipe(recipe, llm, feedback=feedback)
```

to:

```python
            artifact = implement_recipe(recipe, llm, feedback=feedback, plan=plan)
```

(`ValidationError` is already imported in orchestrator.py.)

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v`
Expected: PASS. Note: existing orchestrator tests that queue exactly the implement responses (no plan) will now consume their FIRST queued response as the plan and break. Fix each such test by prepending `_plan_json()` to its `FakeClient([...])` list (a plan call now precedes the first implement). Do this for every `reproduce(...)`-driving test in the file; keep assertions otherwise unchanged. If a test asserts an exact `len(llm.calls)` or `_responses` emptiness, add 1 for the plan call.

- [ ] **Step 5: Run the full suite**

Run: `.venv/bin/pytest -q`
Expected: PASS. In particular re-check `tests/test_cli_reproduce.py` and `tests/test_bench.py`/`tests/test_cli_bench.py`: any FakeClient queue that drives `reproduce` now needs a plan response prepended before the first IMPL. Add `_plan_json()` / a plan JSON string at the right position in each such queue. (bench queues are currently `[PAPERDOC, RECIPE, VERIFY, IMPL]` → become `[PAPERDOC, RECIPE, VERIFY, PLAN, IMPL]`.)

- [ ] **Step 6: Commit**

```bash
git add src/repro/orchestrator.py tests/test_orchestrator.py tests/test_cli_reproduce.py tests/test_bench.py tests/test_cli_bench.py
git commit -m "feat: orchestrator generates a reusable implementation plan per paper"
```

---

### Task 4: CLAUDE.md note + full verification

**Files:**
- Modify: `CLAUDE.md`

- [ ] **Step 1: Run the entire suite**

Run: `.venv/bin/pytest -q`
Expected: PASS (all). If any reproduce-driven test still fails because its FakeClient queue lacks the plan response, fix that queue (prepend the plan JSON before the first implement response).

- [ ] **Step 2: Update CLAUDE.md**

In `CLAUDE.md`, in the architecture/orchestrator description, add one line:

```markdown
Before the repair loop, `orchestrator.reproduce` generates one blind implementation plan (`planner.make_plan`, built from the value-withheld recipe) and passes it to every `implement_recipe` attempt; planning failure falls back to no plan. The plan is method-level (approach/steps/pitfalls) and never contains target values, so blinding holds.
```

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: CLAUDE.md note on the implementation plan stage"
```

---

## Verification (operational, after merge)
Re-run dev (reproduce stage only — recipes unchanged, so reset `reproduce_result.json`/`repro/`/`status.json` per paper, keep `paperdoc.json`/`recipe.json`/`gate.json`):
```bash
.venv/bin/repro bench run --split dev   # plan+reproduce re-run; ingest/recipe cassette-hit
.venv/bin/repro bench report --bench-dir runs/bench_dev
```
Compare numeric_mismatch attempts and reached mean score vs `runs/bench_dev/report_iter7.json`. Report cost.

## Notes for the implementer
- `plan` is duck-typed in `implement_recipe` (uses `.approach`/`.steps`/`.pitfalls`) to avoid importing `ImplementationPlan` (planner imports implementer for `_blinded_recipe_json`, so importing the other way would risk a cycle).
- The plan is generated from the BLINDED recipe — never the raw recipe — so target values cannot enter the plan or the implementer prompt.
- Existing reproduce-driven tests MUST get a plan response prepended to their FakeClient queues; this is the main churn in Task 3.
