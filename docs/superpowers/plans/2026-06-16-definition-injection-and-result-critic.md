# Definition Injection + claim_critic Result-vs-Descriptive Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the implementer/planner each claim's qualitative `definition` (normalization/sign/units, no values) so it implements the right quantity, and let `claim_critic` drop descriptive/cited-dataset facts that aren't reproducible computations.

**Architecture:** `TargetClaim` gains a `definition` field (default ""). The extractor fills it (definition only, no numbers). `implementer._blinded_recipe_json` passes it per claim, the existing value-token scrub stays as the leak backstop, and the implementer prompt tells the model to honor it. `claim_critic.VERIFY_SYSTEM` adds a "computed-result vs descriptive-fact" axis (new reason `descriptive_fact`).

**Tech Stack:** Python 3.11, pydantic v2, pytest. Tests use FakeClient; no network. Run with `.venv/bin/pytest`.

**Spec:** `docs/superpowers/specs/2026-06-16-definition-injection-and-result-critic-design.md`

---

## File structure

| File | Responsibility |
|---|---|
| `src/repro/schemas.py` (modify) | add `definition: str = ""` to `TargetClaim` |
| `src/repro/recipe_extractor.py` (modify) | ask the extractor for `definition` (no numbers) |
| `src/repro/implementer.py` (modify) | pass `definition` in blinded recipe + instruction sentence |
| `src/repro/claim_critic.py` (modify) | `descriptive_fact` judgment in `VERIFY_SYSTEM` |
| `tests/test_implementer_blinding.py` (modify) | definition reaches prompt; value still blinded |
| `tests/test_recipe_extractor.py` (modify) | extractor schema round-trips `definition` |
| `tests/test_claim_critic.py` (modify) | descriptive_fact dropped; result kept |
| `CLAUDE.md` (modify) | note the two new levers |

---

### Task 1: `definition` field — schema, blinding wiring, implementer instruction

**Files:**
- Modify: `src/repro/schemas.py`, `src/repro/implementer.py`
- Test: `tests/test_implementer_blinding.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_implementer_blinding.py` (helpers `_impl_json`, `_blob` already exist there):

```python
def test_definition_reaches_implementer_but_value_still_blinded():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(
                key="gamma", value=2.5, units="",
                tolerance=Tolerance(type="abs", value=0.1), source="Eq 3",
                definition="degree exponent in P(k) ~ k^-gamma, reported as a positive number",
            )
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "degree exponent in P(k)" in blob   # definition is passed to the implementer
    assert "2.5" not in blob                    # target value still withheld
    assert "0.1" not in blob                    # tolerance still withheld


def test_value_accidentally_inside_definition_is_scrubbed():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(
                key="qc", value=0.7317,
                tolerance=Tolerance(type="abs", value=0.02),
                definition="critical occupation probability; note it is about 0.7317 here",
            )
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "0.7317" not in blob                  # value leaked into definition is scrubbed
    assert "[withheld]" in blob
    assert "critical occupation probability" in blob  # the definition text itself survives
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_implementer_blinding.py -k "definition or accidentally" -v`
Expected: FAIL — `definition` is ignored (not on the schema) so "degree exponent in P(k)" is absent from the prompt.

- [ ] **Step 3: Add the schema field**

In `src/repro/schemas.py`, in `class TargetClaim`, add `definition` after `source_quote`:

```python
    source_quote: str = ""
    # qualitative definition of the quantity (normalization, sign convention, units,
    # ratio-vs-count, how it is measured/computed) — NO numeric value. Passed to the
    # implementer (blind-safe) so it computes the right quantity. Default "" for legacy.
    definition: str = ""
    importance: Literal["primary", "secondary"] = "primary"
```

- [ ] **Step 4: Pass `definition` in the blinded recipe**

In `src/repro/implementer.py::_blinded_recipe_json`, extend the per-claim dict:

```python
    data["target_claims"] = [
        {"key": c.key, "units": c.units, "source": c.source, "definition": c.definition}
        for c in recipe.target_claims
    ]
```

- [ ] **Step 5: Tell the implementer to honor the definition**

In `src/repro/implementer.py`, in `IMPLEMENT_INSTRUCTIONS`, add a sentence right before `"Write the results to that file ..."`:

```python
    "Each target_claim has a definition describing exactly what the quantity is — "
    "its normalization, sign convention, units, and how it is measured/computed; "
    "implement each result to match its definition precisely. "
```

- [ ] **Step 6: Run the tests**

Run: `.venv/bin/pytest tests/test_implementer_blinding.py -v`
Expected: PASS (the 2 new + the 4 existing blinding tests).

- [ ] **Step 7: Commit**

```bash
git add src/repro/schemas.py src/repro/implementer.py tests/test_implementer_blinding.py
git commit -m "feat: per-claim definition passed to implementer (blind-safe)"
```

---

### Task 2: extractor fills `definition` (no numbers)

**Files:**
- Modify: `src/repro/recipe_extractor.py`
- Test: `tests/test_recipe_extractor.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_recipe_extractor.py` (helpers `_paper`, `FakeClient` already imported):

```python
def test_extract_recipe_round_trips_definition():
    rj = json.dumps({
        "governing_model": "g",
        "numerical_method": "m",
        "parameters": [],
        "inputs": [],
        "target_claims": [
            {"key": "gamma", "value": 2.5, "units": "",
             "tolerance": {"type": "abs", "value": 0.1}, "source": "Eq 3",
             "definition": "degree exponent in P(k) ~ k^-gamma, positive"}
        ],
        "assumptions": [],
        "confidence": {"target_claims": "high"},
    })
    fake = FakeClient([rj])
    recipe = extract_recipe(_paper(), fake)
    assert recipe.target_claims[0].definition == "degree exponent in P(k) ~ k^-gamma, positive"
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py -k definition -v`
Expected: PASS already at the schema level (definition is on TargetClaim from Task 1) — this test guards the round-trip. If it FAILS, Task 1 Step 3 was skipped; fix that first.

(This test passes once the schema field exists; its purpose is regression protection. The behavioral change is the prompt instruction in Step 3, which is not unit-testable without the live model.)

- [ ] **Step 3: Add the extractor instruction**

In `src/repro/recipe_extractor.py`, in `EXTRACT_INSTRUCTIONS`:

(a) add `definition` to the target_claims schema listing — change:

```python
    "units, tolerance:{type:'rel'|'abs', value:number}, source, source_quote, "
    "importance:'primary'|'secondary'}), assumptions (array of "
```

to:

```python
    "units, tolerance:{type:'rel'|'abs', value:number}, source, source_quote, "
    "definition, importance:'primary'|'secondary'}), assumptions (array of "
```

(b) add the instruction sentence right before `"Never restate a target_claim's numeric value ..."`:

```python
    "For each claim set definition to a short description of WHAT the quantity is — "
    "its normalization, sign convention, units, whether it is a ratio or a count, and "
    "how it is measured or computed — so a reproducer computes the right thing. The "
    "definition MUST NOT contain the numeric value or its magnitude. "
```

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/repro/recipe_extractor.py tests/test_recipe_extractor.py
git commit -m "feat: extractor fills per-claim definition (no numbers)"
```

---

### Task 3: claim_critic drops descriptive/cited-dataset facts

**Files:**
- Modify: `src/repro/claim_critic.py`
- Test: `tests/test_claim_critic.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_claim_critic.py` (helpers `_paper`, `_claim`, `_recipe`, `_verify_response`, `FakeClient` already exist):

```python
def test_descriptive_fact_claim_dropped():
    # a cited-study dataset size is a descriptive fact, not a reproducible result
    paper = _paper("Klovdahl (1985) studied a contact network of 40 individuals.")
    recipe = _recipe([_claim("cited_network_size", 40.0, "network of 40 individuals")])
    llm = FakeClient([_verify_response([
        {"key": "cited_network_size", "keep": False, "reason": "descriptive_fact"},
    ])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == set()
    assert review.dropped[0]["reason"] == "descriptive_fact"


def test_computed_result_claim_kept_alongside_descriptive_axis():
    paper = _paper("We compute the percolation threshold p_c = 0.59 for this lattice.")
    recipe = _recipe([_claim("p_c", 0.59, "percolation threshold p_c = 0.59")])
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == {"p_c"}


def test_descriptive_fact_instruction_in_prompt():
    paper = _paper("p_c = 0.59 is the computed threshold")
    recipe = _recipe([_claim("p_c", 0.59, "p_c = 0.59")])
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    verify_claims(paper, recipe, llm)
    system, _ = llm.calls[0]
    assert "descriptive_fact" in system
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_claim_critic.py -k "descriptive" -v`
Expected: FAIL — `test_descriptive_fact_instruction_in_prompt` fails (the string isn't in `VERIFY_SYSTEM` yet). The drop/keep tests pass already (the LLM verdict drives them) but the instruction test pins the prompt change.

- [ ] **Step 3: Add the judgment axis to `VERIFY_SYSTEM`**

In `src/repro/claim_critic.py`, in `VERIFY_SYSTEM`, insert this sentence right after `"(a) it is a quantity the paper COMPUTED, measured, or reported as a RESULT (not an input the reproduction would SET); "` and before `"(b) ..."`:

```python
    "and it is a quantity the paper's OWN method computes or measures (a reproducible "
    "result), NOT a descriptive fact about a cited study or dataset (e.g. a cited "
    "work's network size, a dataset's sample count, a reported hardware/CPU time) — "
    "drop those with reason=descriptive_fact; "
```

And add `descriptive_fact` to the reason vocabulary — change:

```python
    "reason (is_input | value_mismatch | key_mismatch). Reply with a single JSON object."
```

to:

```python
    "reason (is_input | value_mismatch | key_mismatch | descriptive_fact). "
    "Reply with a single JSON object."
```

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/test_claim_critic.py -v`
Expected: PASS (existing + 3 new).

- [ ] **Step 5: Commit**

```bash
git add src/repro/claim_critic.py tests/test_claim_critic.py
git commit -m "feat: claim_critic drops descriptive/cited-dataset facts (descriptive_fact)"
```

---

### Task 4: CLAUDE.md note + full verification

**Files:**
- Modify: `CLAUDE.md`

- [ ] **Step 1: Run the entire suite**

Run: `.venv/bin/pytest -q`
Expected: PASS (all).

- [ ] **Step 2: Update CLAUDE.md**

In the "LLM layer" / recipe-stage description area (the bullet that mentions `claim_critic.verify_claims` near the top of Architecture, around the Ingestor bullet), append after the existing claim_critic sentence:

```markdown
Each claim also carries a qualitative `definition` (normalization/sign/units/how-measured, no numeric value) that the extractor fills and `implementer._blinded_recipe_json` forwards blind-safely, so the implementer computes the right quantity (addresses sign/normalization/unit `numeric_mismatch`); and `claim_critic` drops descriptive/cited-dataset facts (`reason=descriptive_fact`) that are not reproducible computations.
```

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: CLAUDE.md note on definition injection + descriptive_fact"
```

---

## Verification (operational, after merge)

The extractor prompt changed → recipe-extraction cassettes miss → re-extract from the recipe stage. Keep `paperdoc.json`; reset `recipe.json`/`gate.json`/`claims_review.json`/`reproduce_result.json`/`final_artifact.json`/`repro/`/`status.json` per paper under `runs/bench_dev/`:

```bash
.venv/bin/repro bench run --split dev
.venv/bin/repro bench report --bench-dir runs/bench_dev --format json > runs/bench_dev/report_iter11_definition.json
```

Compare vs `runs/bench_dev/report_iter10_claimcritic.json`: did sign/normalization/unit `numeric_mismatch` claims drop? did `descriptive_fact` appear in claim-drop reasons (and 1011.5950 stop being a fake `mostly_reproduced`)? change in `reproduced`/`acceptable`; report cost. This re-run is costlier than iter10 because the recipe stage now re-runs live.

## Notes for the implementer
- `definition` is qualitative ONLY (no numeric value/magnitude); the existing value-token scrub in `_blinded_recipe_json` is the leak backstop, and the extractor prompt forbids numbers in it.
- Do NOT change the reproduce-stage `critic.find_echoed_outputs` / `verify(echoed_keys=)` hardcode safety net, the output contract, or executor isolation.
- `_Verdict.reason` is a free string, so `descriptive_fact` needs no schema change — only the prompt vocabulary.
