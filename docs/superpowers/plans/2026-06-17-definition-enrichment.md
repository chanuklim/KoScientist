# Per-Claim Definition Enrichment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Strengthen the recipe extractor so every target_claim's `definition` is mandatory and captures the quantity's value-free *expected form* (range/sign/normalization/units/limits), the proven information-injection lever (iter11) against `numeric_mismatch` buckets ② normalization/unit/OOM, ③ sign/branch, ④ degenerate.

**Architecture:** Extraction-only, one source file. `definition` already flows blind-safely to the implementer via `implementer._blinded_recipe_json` (`{key, units, source, definition}`) and the implementer already attends to it ([implementer.py:43-45](../../../src/repro/implementer.py)). So a richer `definition` reaches the implementer with no plumbing change — exactly iter11's mechanism, strengthened. No schema change, no implementer/executor/verifier change (keeps a clean single-lever A/B and avoids iter14-style ValidationErrors).

**Tech Stack:** Python 3.11, Pydantic v2 schemas, pytest. Tests use `FakeClient` (no network). Spec: [docs/superpowers/specs/2026-06-17-definition-enrichment-design.md](../specs/2026-06-17-definition-enrichment-design.md).

**Blinding (do not weaken):** `definition` carries *form* ("a probability in [0,1]"), never *value* ("≈0.59"). Defenses retained: the extractor prompt ban + the `_blinded_recipe_json` value-token scrub backstop (already pinned by `test_implementer_blinding.py::test_value_accidentally_inside_definition_is_scrubbed`). The existing test `test_recipe_extractor.py::test_prompt_requests_definition` pins the literal phrase `"MUST NOT contain the numeric value"`, so the rewrite MUST keep that phrase verbatim.

---

## Task 1: Enrich the extractor's per-claim `definition` instruction

**Files:**
- Modify: `src/repro/recipe_extractor.py:51-54` (the `definition` clause inside `EXTRACT_INSTRUCTIONS`)
- Test: `tests/test_recipe_extractor.py`

- [ ] **Step 1: Write the failing prompt-pin test**

Add to `tests/test_recipe_extractor.py`:

```python
def test_prompt_requires_enriched_form_definition():
    from repro.recipe_extractor import EXTRACT_INSTRUCTIONS as I
    low = I.lower()
    # definition is mandatory for every claim
    assert "every claim" in low
    # value-free EXPECTED FORM dimensions are demanded
    assert "expected form" in low
    assert "admissible range" in low
    assert "sign convention" in low
    assert "normalization" in low
    assert "dimension class" in low
    # reinforced no-value ban: keep the legacy phrase AND add stronger tokens
    assert "MUST NOT contain the numeric value" in I
    assert "order of magnitude" in low
    assert "approximate" in low
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py::test_prompt_requires_enriched_form_definition -q`
Expected: FAIL (current prompt lacks "every claim", "expected form", "admissible range", "dimension class", "order of magnitude", "approximate").

- [ ] **Step 3: Rewrite the `definition` clause in `EXTRACT_INSTRUCTIONS`**

In `src/repro/recipe_extractor.py`, replace exactly these four lines (51-54):

```python
    "For each claim set definition to a short description of WHAT the quantity is — "
    "its normalization, sign convention, units, whether it is a ratio or a count, and "
    "how it is measured or computed — so a reproducer computes the right thing. The "
    "definition MUST NOT contain the numeric value or its magnitude. "
```

with:

```python
    "For EVERY claim you MUST set definition to a concise but complete, value-free "
    "description of the quantity's EXPECTED FORM, so a reproducer computes the right "
    "thing and can recognize a wrong result by its shape. For THIS quantity, cover: "
    "(1) what it is and how it is measured or computed; (2) its admissible range or "
    "bounds (e.g. a probability in [0,1]; strictly positive; a real number that may be "
    "negative; a percentage in [0,100]); (3) its sign convention; (4) its normalization "
    "(per-node vs total, fraction vs count vs percentage, divided by what); (5) its "
    "units or dimension class (dimensionless, a rate, a length, bits vs nats); (6) any "
    "limiting or qualitative behaviour that pins the form (e.g. tends to 1 as the system "
    "grows; diverges at the critical point). State the ACTUAL form of THIS quantity "
    "(say 'may be negative' or 'is a percentage 0-100' when that is true) — do not "
    "assume a default. The definition MUST NOT contain the numeric value, its magnitude, "
    "its order of magnitude, or an approximate or rounded value — downstream "
    "verification is blind. Keep it to a few clauses. "
```

- [ ] **Step 4: Run the new test to verify it passes**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py::test_prompt_requires_enriched_form_definition -q`
Expected: PASS

- [ ] **Step 5: Run the extractor + blinding suites to confirm no regression**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py tests/test_implementer_blinding.py tests/test_implementer.py -q`
Expected: PASS (in particular `test_prompt_requests_definition` still passes because the `"MUST NOT contain the numeric value"` phrase is retained; the implementer blinding tests are unaffected).

- [ ] **Step 6: Commit**

```bash
git add src/repro/recipe_extractor.py tests/test_recipe_extractor.py
git commit -m "feat: enrich per-claim definition to mandatory value-free expected form"
```

---

## Task 2: Round-trip guard for a rich form-bearing definition

**Files:**
- Test: `tests/test_recipe_extractor.py`

This pins that a rich, multi-clause form definition survives extraction unchanged (defense-in-depth; the schema already supports it, so this is a characterization/guard test that should pass immediately).

- [ ] **Step 1: Write the guard test**

Add to `tests/test_recipe_extractor.py`:

```python
def test_extract_recipe_round_trips_rich_form_definition():
    rich = ("critical percolation threshold; a probability in [0,1]; dimensionless; "
            "the occupation fraction at which a giant component first appears; "
            "tends to a finite limit as the system grows")
    rj = json.dumps({
        "governing_model": "g", "numerical_method": "m", "parameters": [], "inputs": [],
        "target_claims": [
            {"key": "pc", "value": 0.59, "units": "",
             "tolerance": {"type": "abs", "value": 0.01}, "source": "Fig 1",
             "definition": rich}
        ],
        "assumptions": [], "confidence": {"target_claims": "high"},
    })
    recipe = extract_recipe(_paper(), FakeClient([rj]))
    assert recipe.target_claims[0].definition == rich
```

- [ ] **Step 2: Run it to verify it passes**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py::test_extract_recipe_round_trips_rich_form_definition -q`
Expected: PASS (no source change needed; `_paper`, `extract_recipe`, `FakeClient`, `json` are already imported at the top of the file).

- [ ] **Step 3: Commit**

```bash
git add tests/test_recipe_extractor.py
git commit -m "test: guard rich form-bearing definition survives extraction"
```

---

## Task 3: Update CLAUDE.md recipe-stage description

**Files:**
- Modify: `CLAUDE.md` (the bench recipe-stage paragraph describing the `definition` field)

- [ ] **Step 1: Update the `definition` sentence**

In `CLAUDE.md`, replace:

```
Each claim also carries a qualitative `definition` (normalization/sign/units/how-measured, no numeric value) that the extractor fills and `implementer._blinded_recipe_json` forwards blind-safely, so the implementer computes the right quantity (addresses sign/normalization/unit `numeric_mismatch`);
```

with:

```
Each claim also carries a mandatory, value-free `definition` capturing the quantity's expected FORM (admissible range/bounds, sign, normalization, units/dimension class, limiting behaviour — never the numeric value or its magnitude) that the extractor fills for every claim and `implementer._blinded_recipe_json` forwards blind-safely, so the implementer computes the right quantity and can recognize a wrong result by its shape (addresses sign/normalization/unit/degenerate `numeric_mismatch`);
```

- [ ] **Step 2: Verify the full suite is still green**

Run: `.venv/bin/pytest -q`
Expected: PASS (docs-only change; no behavior change).

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: CLAUDE.md note on enriched value-free definition (expected form)"
```

---

## Operational verification (NOT a coding task — costly, real API, user-triggered)

After the code lands, this is the clean single-lever A/B (do not run in CI). The extractor prompt changed → recipes RE-EXTRACT (cassette miss); reset from the recipe stage, keep `paperdoc.json`:

```bash
# reset recipe stage downward per paper (keep paperdoc.json), then:
.venv/bin/repro bench run --split dev
.venv/bin/repro bench report --bench-dir runs/bench_dev --format json > runs/bench_dev/report_iter15.json
```

Compare vs the committed iter13 baseline, in priority order (per the spec):
- **PRIMARY:** per-claim mean score over the SAME reached-reproduce set, before vs after.
- **MECHANISTIC:** count claims failing as ② OOM ≥10× / ③ sign-flip / ④ degenerate-0 (and NaN/inf), before vs after; report `definition` population rate (target ~100% vs ~22%).
- **GUARD:** whole-corpus `acceptable` is noise-dominated (6-11 paper band); do NOT claim a win from a 1-2 paper bump; if ambiguous, repeat the A/B 2-3×.

---

## Self-review checklist (completed during planning)

- **Spec coverage:** extractor enrichment (Task 1), blinding retained (Task 1 keeps the ban phrase + existing scrub tests), round-trip (Task 2), docs (Task 3). Operational A/B captured as a non-coding section. ✅
- **Placeholder scan:** none — every step has exact paths, full code, exact commands, expected output. ✅
- **Type consistency:** no new types/signatures; only a string-literal change inside `EXTRACT_INSTRUCTIONS` and new tests reusing existing imports (`json`, `extract_recipe`, `FakeClient`, `_paper`). ✅
