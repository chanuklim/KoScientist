# Parameter Role Reclassification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Distinguish unstated parameters that the reproduction may freely choose (`free`, e.g. sweep/limit variables) from genuinely-missing required constants, so the `under_specified` gate stops over-blocking reproducible papers.

**Architecture:** `Parameter` gains `free: bool = False`. The recipe extractor (one pass) sets `free=true` for unstated sweep/control/limit variables. `recipe_gate.under_specified` counts only unstated-and-not-free parameters. The implementer is told to pick sensible values for `free` parameters. No new LLM calls; `free=False` default keeps all existing behavior.

**Tech Stack:** Python 3.11, pydantic v2, pytest. Tests use FakeClient; no network. Run with `.venv/bin/pytest`.

**Spec:** `docs/superpowers/specs/2026-06-15-parameter-role-reclassification-design.md`

---

## File structure

| File | Responsibility |
|---|---|
| `src/repro/schemas.py` (modify) | `Parameter.free: bool = False` |
| `src/repro/recipe_extractor.py` (modify) | parameters shape gains `free`; instruction to classify unstated params |
| `src/repro/recipe_gate.py` (modify) | `under_specified` counts only unstated-and-not-free |
| `src/repro/implementer.py` (modify) | one-line instruction: choose sensible values for `free` params |
| `tests/test_schemas.py`, `tests/test_recipe_gate.py`, `tests/test_recipe_extractor.py`, `tests/test_implementer.py` (modify) | tests |

---

### Task 1: `Parameter.free` schema field

**Files:**
- Modify: `src/repro/schemas.py`
- Test: `tests/test_schemas.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_schemas.py`:

```python
def test_parameter_free_defaults_false():
    from repro.schemas import Parameter
    p = Parameter(name="k", value="3.0")
    assert p.free is False
    p2 = Parameter(name="N", value="system size", stated=False, free=True)
    assert p2.free is True and p2.stated is False
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_schemas.py -k parameter_free -v`
Expected: FAIL (unexpected keyword `free`).

- [ ] **Step 3: Implement**

In `src/repro/schemas.py`, the `Parameter` model currently is:

```python
class Parameter(BaseModel):
    name: str
    value: str  # string keeps "1.0", "exponential", "[1,2,3]" all expressible
    units: str = ""
    # False when the paper does not state a concrete value (value then holds a
    # description, not a number). Default True keeps legacy recipes unchanged.
    stated: bool = True
```

Add the `free` field after `stated`:

```python
class Parameter(BaseModel):
    name: str
    value: str  # string keeps "1.0", "exponential", "[1,2,3]" all expressible
    units: str = ""
    # False when the paper does not state a concrete value (value then holds a
    # description, not a number). Default True keeps legacy recipes unchanged.
    stated: bool = True
    # Only meaningful when stated is False: True if the reproduction may freely
    # choose this value (a sweep/control/limit variable like system size or
    # realization count), False if it is a required constant the paper omitted.
    # Default False -> legacy unstated params count as required (current behavior).
    free: bool = False
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_schemas.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/repro/schemas.py tests/test_schemas.py
git commit -m "feat: Parameter.free flag for free vs required-missing unstated params"
```

---

### Task 2: gate counts only unstated-and-not-free

**Files:**
- Modify: `src/repro/recipe_gate.py`
- Test: `tests/test_recipe_gate.py`

- [ ] **Step 1: Write the failing tests**

The existing `_param(name, stated=True)` helper in `tests/test_recipe_gate.py` builds `Parameter(name, value, stated)`. Add a `free` arg and new tests. Replace the helper:

```python
def _param(name, stated=True, free=False):
    return Parameter(name=name, value=("1.0" if stated else "not stated"), stated=stated, free=free)
```

Add these tests:

```python
def test_free_unstated_params_not_counted_under_specified():
    # 3 unstated but all free -> not under_specified (reproduction may choose them)
    r = _recipe(parameters=[_param("N", False, free=True), _param("reps", False, free=True),
                            _param("L", False, free=True)])
    assert "under_specified" not in gate_recipe(r).reasons


def test_required_missing_still_gated_with_free_present():
    # 3 required-missing (free=False) + some free -> still under_specified on the 3
    r = _recipe(parameters=[_param("a", False), _param("b", False), _param("c", False),
                            _param("N", False, free=True)])
    res = gate_recipe(r)
    assert "under_specified" in res.reasons
    assert "a" in res.details["under_specified"] and "N" not in res.details["under_specified"]


def test_free_below_threshold_required_passes():
    # only 1 required-missing (b), rest free or stated -> below threshold -> passes that rule
    r = _recipe(parameters=[_param("b", False), _param("N", False, free=True),
                            _param("c"), _param("d")])
    assert "under_specified" not in gate_recipe(r).reasons
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_recipe_gate.py -k "free or required_missing" -v`
Expected: FAIL (free params still counted, so `test_free_unstated_params_not_counted_under_specified` fails).

- [ ] **Step 3: Implement**

In `src/repro/recipe_gate.py`, change the `under_specified` block. Replace:

```python
    unstated = [p.name for p in recipe.parameters if not p.stated]
    n_params = len(recipe.parameters)
    if len(unstated) >= _MIN_UNSTATED_ABS or (
        len(unstated) >= 2 and len(unstated) >= _MIN_UNSTATED_FRAC * n_params
    ):
        reasons["under_specified"] = (
            f"{len(unstated)}/{n_params} parameters have no stated value "
            f"(would require guessing): {', '.join(unstated)}"
        )
```

with:

```python
    # Only required-missing params gate; free (sweep/control/limit) params are not
    # missing values — the reproduction picks them.
    unstated = [p.name for p in recipe.parameters if not p.stated and not p.free]
    n_params = len(recipe.parameters)
    if len(unstated) >= _MIN_UNSTATED_ABS or (
        len(unstated) >= 2 and len(unstated) >= _MIN_UNSTATED_FRAC * n_params
    ):
        reasons["under_specified"] = (
            f"{len(unstated)}/{n_params} parameters have no stated value "
            f"(would require guessing): {', '.join(unstated)}"
        )
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_recipe_gate.py -v`
Expected: PASS (existing under_specified tests still pass because their `_param(..., False)` calls default `free=False` → counted as required; plus the 3 new tests).

- [ ] **Step 5: Commit**

```bash
git add src/repro/recipe_gate.py tests/test_recipe_gate.py
git commit -m "feat: under_specified gate counts only required-missing (free params exempt)"
```

---

### Task 3: extractor classifies unstated params (free vs required)

**Files:**
- Modify: `src/repro/recipe_extractor.py`
- Test: `tests/test_recipe_extractor.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_recipe_extractor.py`:

```python
def test_prompt_requests_free_classification():
    from repro.recipe_extractor import EXTRACT_INSTRUCTIONS
    from repro.recipe_extractor import extract_recipe
    from repro.schemas import PaperDoc
    from repro.llm import FakeClient
    import json

    assert "free" in EXTRACT_INSTRUCTIONS  # parameters shape mentions free
    recipe_json = json.dumps({
        "governing_model": "m", "numerical_method": "n",
        "parameters": [
            {"name": "k", "value": "3.0", "units": "", "stated": True, "free": False},
            {"name": "N", "value": "system size", "units": "", "stated": False, "free": True},
        ],
        "inputs": [], "target_claims": [], "assumptions": [], "confidence": {},
    })
    recipe = extract_recipe(PaperDoc(paper_id="p"), FakeClient([recipe_json]))
    assert recipe.parameters[1].free is True and recipe.parameters[1].stated is False
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py -k free -v`
Expected: FAIL (`EXTRACT_INSTRUCTIONS` has no "free").

- [ ] **Step 3: Implement**

In `src/repro/recipe_extractor.py`, the parameters shape in `EXTRACT_INSTRUCTIONS` currently reads `parameters (array of {name, value, units, stated:boolean})`. Change it to include `free`:

```python
    "(string), parameters (array of {name, value, units, stated:boolean, free:boolean}), inputs (array of "
```

Then extend the parameter instruction. The current text is:

```python
    "For each parameter, put the CONCRETE numeric value the paper states (in text "
    "or a table) into value and set stated:true. If the paper does NOT state a "
    "concrete value, set stated:false and put a short description in value — never "
    "invent or guess a number. "
```

Replace it with:

```python
    "For each parameter, put the CONCRETE numeric value the paper states (in text "
    "or a table) into value and set stated:true (free:false). If the paper does NOT "
    "state a concrete value, set stated:false and put a short description in value — "
    "never invent or guess a number — and set free:true if the reproduction may "
    "freely choose it (a sweep/control/limit variable such as system size, number of "
    "realizations, lattice size, an axis the paper varies, or a limit like N->infinity), "
    "or free:false if it is a specific constant the paper used but did not state. "
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/repro/recipe_extractor.py tests/test_recipe_extractor.py
git commit -m "feat: extractor classifies unstated params as free vs required"
```

---

### Task 4: implementer note for free params

**Files:**
- Modify: `src/repro/implementer.py`
- Test: `tests/test_implementer.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_implementer.py`:

```python
def test_implement_prompt_notes_free_parameters():
    from repro.implementer import IMPLEMENT_INSTRUCTIONS
    assert "free" in IMPLEMENT_INSTRUCTIONS
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_implementer.py -k free_parameters -v`
Expected: FAIL (no "free" in IMPLEMENT_INSTRUCTIONS).

- [ ] **Step 3: Implement**

In `src/repro/implementer.py`, the `IMPLEMENT_INSTRUCTIONS` string ends with `"Write the results to that file (do not only print them). Output JSON only.\n\n"` then `"RECIPE JSON:\n"`. Insert a free-parameter note immediately before the `"Write the results to that file..."` sentence. Find:

```python
    "prefer analytic or deterministic numerical methods over brute-force "
    "simulation when the recipe permits. "
    "Write the results to that file (do not only print them). Output JSON only.\n\n"
```

Replace with:

```python
    "prefer analytic or deterministic numerical methods over brute-force "
    "simulation when the recipe permits. "
    "A parameter with \"free\": true is not fixed by the paper — choose a sensible "
    "standard value (e.g. a large system size, enough realizations); the target "
    "results are asymptotic/limit values robust to the exact choice. "
    "Write the results to that file (do not only print them). Output JSON only.\n\n"
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_implementer.py -v`
Expected: PASS.

- [ ] **Step 5: Run full suite + commit**

Run: `.venv/bin/pytest -q`
Expected: PASS (all).

```bash
git add src/repro/implementer.py tests/test_implementer.py
git commit -m "feat: implementer chooses sensible values for free parameters"
```

---

### Task 5: CLAUDE.md note

**Files:**
- Modify: `CLAUDE.md`

- [ ] **Step 1: Update CLAUDE.md**

In the Benchmark-layer / recipe_gate description, add one sentence:

```markdown
`recipe_gate`'s `under_specified` only counts unstated parameters marked `free=False` (required constants the paper omitted); parameters the extractor marks `free=True` (sweep/control/limit variables the reproduction may choose) are exempt, so the gate no longer over-blocks papers that merely sweep a variable.
```

- [ ] **Step 2: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: CLAUDE.md note on free-parameter exemption in under_specified"
```

---

## Verification (operational, after merge)
Re-run dev from the recipe stage (extractor prompt changed → recipes must be re-extracted; keep `paperdoc.json`, reset `recipe.json`/`gate.json`/`claims_review.json`/`reproduce_result.json`/`repro/`/`status.json`):
```bash
.venv/bin/repro bench run --split dev
.venv/bin/repro bench report --bench-dir runs/bench_dev
```
Compare `under_specified` count and `reached_reproduce` vs `runs/bench_dev/report_iter8_plan.json`. **Honest signal:** do newly-reached papers actually reproduce (acceptable ↑), or just move into reproduce-stage numeric_mismatch? Report cost.

## Notes for the implementer
- `free=False` default means every existing test and on-disk recipe behaves exactly as before; the gate only changes when a param is explicitly `free=True`.
- Do not change `_blinded_recipe_json` — `free`/`stated` are not target values, so they pass through to the implementer harmlessly (and usefully).
- Order tasks 1→4 (schema first; gate, extractor, implementer each depend on the `free` field existing).
