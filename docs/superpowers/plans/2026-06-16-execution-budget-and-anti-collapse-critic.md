# Execution Budget + Anti-Collapse Critic Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give generated code more wall-time/repair attempts and steer it toward deterministic methods (Lever 1), and add a deterministic anti-collapse critic that warns the repair loop when distinct output keys share one value (Lever 2, feedback-only).

**Architecture:** Lever 1 changes budget knob defaults (executor timeout, repair iterations, loop budget) and the implementer prompt. Lever 2 adds `critic.find_collapsed_outputs` (mirrors the echo critic) and wires a blind-safe hint into the orchestrator's repair feedback — never into scoring.

**Tech Stack:** Python 3.11, pydantic v2, pytest. Tests use FakeClient/LocalSubprocessExecutor; no network. Run with `.venv/bin/pytest`.

**Spec:** `docs/superpowers/specs/2026-06-16-execution-budget-and-anti-collapse-critic-design.md`

---

## File structure

| File | Responsibility |
|---|---|
| `src/repro/critic.py` (modify) | add `find_collapsed_outputs` |
| `src/repro/orchestrator.py` (modify) | wire collapse hint into repair feedback (not scoring) |
| `src/repro/executor.py` (modify) | `VenvExecutor` default timeout 120→300 |
| `src/repro/bench.py` (modify) | `BenchConfig` defaults 300/7/2400 |
| `src/repro/cli.py` (modify) | bench-run parser defaults 300/7/2400; extract `build_parser()` |
| `src/repro/implementer.py` (modify) | prompt: 90s→300s + deterministic steering |
| `tests/test_critic.py` (modify) | `find_collapsed_outputs` tests |
| `tests/test_orchestrator.py` (modify) | collapse hint reaches next attempt; blinding |
| `tests/test_venv_executor.py` (modify) | default timeout 300 |
| `tests/test_bench.py` (modify) | BenchConfig defaults |
| `tests/test_cli_bench.py` (modify) | bench-run parser defaults |
| `tests/test_implementer.py` (modify) | prompt regression (300s present, no "90 seconds") |
| `CLAUDE.md` (modify) | note both levers |

---

### Task 1: `find_collapsed_outputs` critic

**Files:**
- Modify: `src/repro/critic.py`
- Test: `tests/test_critic.py`

- [ ] **Step 1: Write the failing tests**

In `tests/test_critic.py`, change the import line `from repro.critic import find_echoed_outputs` to:

```python
from repro.critic import find_collapsed_outputs, find_echoed_outputs
```

Then add at the end of the file:

```python
# --- anti-collapse critic ---

def test_collapse_flags_distinct_keys_sharing_value():
    assert find_collapsed_outputs({"a": 0.5, "b": 0.5, "c": 0.7}) == ["a", "b"]


def test_collapse_exempts_zero():
    assert find_collapsed_outputs({"a": 0.0, "b": 0.0}) == []


def test_collapse_ignores_nonfinite():
    assert find_collapsed_outputs({"a": float("nan"), "b": float("nan")}) == []


def test_collapse_none_when_all_distinct():
    assert find_collapsed_outputs({"a": 1.0, "b": 2.0, "c": 3.0}) == []


def test_collapse_single_key_never_flagged():
    assert find_collapsed_outputs({"a": 1.0}) == []
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_critic.py -k collapse -v`
Expected: FAIL with ImportError (`find_collapsed_outputs` not defined).

- [ ] **Step 3: Implement the function**

In `src/repro/critic.py`, add this function (place it after the `_close` helper near the top; it reuses the existing `_REL_TOL` constant and the already-imported `math`):

```python
def find_collapsed_outputs(produced: dict[str, float]) -> list[str]:
    """Keys whose produced value equals another key's value — distinct quantities
    collapsed onto a single computation. Zero is exempt (ubiquitous and often a
    legitimate result; cf. the echo critic) and non-finite values are ignored.
    Feedback-only signal: it never affects scoring."""
    items = [
        (k, float(v))
        for k, v in produced.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
        and math.isfinite(v) and v != 0.0
    ]
    flagged: set[str] = set()
    for i, (ka, va) in enumerate(items):
        for kb, vb in items[i + 1:]:
            if _close(va, vb):
                flagged.add(ka)
                flagged.add(kb)
    return sorted(flagged)
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_critic.py -v`
Expected: PASS (existing echo tests + 5 new collapse tests).

- [ ] **Step 5: Commit**

```bash
git add src/repro/critic.py tests/test_critic.py
git commit -m "feat: find_collapsed_outputs critic (distinct keys sharing a value)"
```

---

### Task 2: wire collapse hint into repair feedback

**Files:**
- Modify: `src/repro/orchestrator.py`
- Test: `tests/test_orchestrator.py`

- [ ] **Step 1: Write the failing test**

In `tests/test_orchestrator.py`, add (it already imports `json`, `sys`, `FakeClient`, `reproduce`, `Budget`, `ReproductionRecipe`, `TargetClaim`, `Tolerance`, `LocalSubprocessExecutor`, and has the `_plan_json` helper):

```python
def test_collapsed_outputs_hint_reaches_next_attempt(tmp_path):
    from repro.implementer import IMPLEMENT_SYSTEM
    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[
            TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01)),
            TargetClaim(key="y", value=2.0, tolerance=Tolerance(type="abs", value=0.01)),
        ],
    )
    collide = json.dumps({
        "files": {"main.py":
            "import json, os\n"
            "open(os.environ['REPRO_RESULTS_PATH'],'w').write(json.dumps({'x': 0.5, 'y': 0.5}))\n"},
        "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})
    # plan, attempt0 (collapsed outputs), attempt1 (same; only its prompt is inspected)
    llm = FakeClient([_plan_json(), collide, collide])
    reproduce(recipe, llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=2))
    impl_calls = [parts for (system, parts) in llm.calls if system == IMPLEMENT_SYSTEM]
    blob = " ".join(p["text"] for p in impl_calls[-1] if p["type"] == "text")
    assert "compute each separately" in blob          # collapse hint reached the repair prompt
    assert "x" in blob and "y" in blob                # the collapsed keys are named
    assert "1.0" not in blob and "2.0" not in blob    # blinding: hint adds no target values
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_orchestrator.py -k collapsed -v`
Expected: FAIL ("compute each separately" not in blob — no collapse wiring yet).

- [ ] **Step 3: Add the import**

In `src/repro/orchestrator.py`, change `from .critic import find_echoed_outputs` to:

```python
from .critic import find_collapsed_outputs, find_echoed_outputs
```

- [ ] **Step 4: Compute collapsed keys and append the hint**

In `src/repro/orchestrator.py`, inside the repair loop, find this block:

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
        attempt.repair_feedback = feedback[:_FEEDBACK_LOG_CHARS]
```

Replace it with (append a collapse hint to whichever feedback was built; collapse is computed only for a clean run and never touches scoring):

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

- [ ] **Step 5: Run tests**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v`
Expected: PASS (new collapse test + all existing orchestrator tests).

- [ ] **Step 6: Commit**

```bash
git add src/repro/orchestrator.py tests/test_orchestrator.py
git commit -m "feat: append anti-collapse hint to repair feedback (blind-safe, not scored)"
```

---

### Task 3: execution budget knob defaults (300 / 7 / 2400)

**Files:**
- Modify: `src/repro/executor.py`, `src/repro/bench.py`, `src/repro/cli.py`
- Test: `tests/test_venv_executor.py`, `tests/test_bench.py`, `tests/test_cli_bench.py`

- [ ] **Step 1: Write the failing tests**

In `tests/test_venv_executor.py`, add:

```python
def test_venv_executor_default_timeout_is_300(tmp_path):
    ex = VenvExecutor(tmp_path / "venv")
    assert ex.timeout_s == 300.0
```

In `tests/test_bench.py`, add:

```python
def test_bench_config_budget_defaults():
    cfg = BenchConfig(split_name="dev", bench_dir=__import__("pathlib").Path("x"))
    assert cfg.timeout_s == 300.0
    assert cfg.max_iterations == 7
    assert cfg.max_wall_time_s == 2400.0
```

In `tests/test_cli_bench.py`, change the import `from repro.cli import main` to `from repro.cli import build_parser, main`, then add:

```python
def test_bench_run_parser_budget_defaults():
    args = build_parser().parse_args(["bench", "run", "--split", "dev"])
    assert args.timeout == 300.0
    assert args.max_iterations == 7
    assert args.max_wall_time == 2400.0
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_venv_executor.py::test_venv_executor_default_timeout_is_300 tests/test_bench.py::test_bench_config_budget_defaults -v`
Expected: FAIL (current defaults are 120/120/5/900). The CLI test will also fail with ImportError until Step 5 adds `build_parser`.

- [ ] **Step 3: Bump the VenvExecutor default**

In `src/repro/executor.py`, in `VenvExecutor.__init__`, change `timeout_s: float = 120.0,` to `timeout_s: float = 300.0,`. (Leave `install_timeout_s` and `LocalSubprocessExecutor`'s 60.0 default unchanged.)

- [ ] **Step 4: Bump the BenchConfig defaults**

In `src/repro/bench.py`, in `class BenchConfig`, change:

```python
    timeout_s: float = 120.0
    max_iterations: int = 5
    max_wall_time_s: float = 900.0
```

to:

```python
    timeout_s: float = 300.0
    max_iterations: int = 7
    max_wall_time_s: float = 2400.0
```

- [ ] **Step 5: Extract `build_parser()` and bump the bench-run defaults**

In `src/repro/cli.py`, refactor `main` so the parser is testable. Replace the start of `main`:

```python
def main(argv: list[str] | None = None, llm=None) -> int:
    parser = argparse.ArgumentParser(prog="repro")
    sub = parser.add_subparsers(dest="cmd", required=True)
```

with a new `build_parser` function that contains the entire parser construction, and a slim `main`:

```python
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="repro")
    sub = parser.add_subparsers(dest="cmd", required=True)
```

Move every line of parser construction (all the `sub.add_parser(...)` blocks through `co.set_defaults(func=cmd_cost)`) into `build_parser`, ending it with `return parser`. Then replace the old tail of `main` (the final two lines `args = parser.parse_args(argv)` / `return args.func(args, llm)`) so `main` becomes exactly:

```python
def main(argv: list[str] | None = None, llm=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args, llm)
```

Then, in the bench-run parser block inside `build_parser`, change the three defaults:

```python
    br.add_argument("--timeout", type=float, default=120.0, help="per-attempt executor timeout seconds")
    br.add_argument("--max-iterations", dest="max_iterations", type=int, default=5)
    br.add_argument("--max-wall-time", dest="max_wall_time", type=float, default=900.0,
```

to:

```python
    br.add_argument("--timeout", type=float, default=300.0, help="per-attempt executor timeout seconds")
    br.add_argument("--max-iterations", dest="max_iterations", type=int, default=7)
    br.add_argument("--max-wall-time", dest="max_wall_time", type=float, default=2400.0,
```

(Keep the rest of the `--max-wall-time` line — its `help=...` — intact.)

- [ ] **Step 6: Run tests**

Run: `.venv/bin/pytest tests/test_venv_executor.py tests/test_bench.py tests/test_cli_bench.py tests/test_cli.py -v`
Expected: PASS (the 3 new default tests + all existing CLI/bench tests still pass — the `build_parser` extraction is behavior-preserving).

- [ ] **Step 7: Commit**

```bash
git add src/repro/executor.py src/repro/bench.py src/repro/cli.py tests/test_venv_executor.py tests/test_bench.py tests/test_cli_bench.py
git commit -m "feat: raise bench execution budget to 300s/7 iters/2400s; extract build_parser"
```

---

### Task 4: implementer prompt — deterministic steering + wall-time alignment

**Files:**
- Modify: `src/repro/implementer.py`
- Test: `tests/test_implementer.py`

- [ ] **Step 1: Write the failing test**

In `tests/test_implementer.py`, add (use a local import so it works regardless of the file's existing imports):

```python
def test_implement_instructions_state_300s_and_determinism():
    from repro.implementer import IMPLEMENT_INSTRUCTIONS
    assert "300 seconds" in IMPLEMENT_INSTRUCTIONS
    assert "90 seconds" not in IMPLEMENT_INSTRUCTIONS  # old limit removed
    assert "Monte" in IMPLEMENT_INSTRUCTIONS           # deterministic-vs-stochastic steering present
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_implementer.py -k 300s -v`
Expected: FAIL ("300 seconds" not present; "90 seconds" still present).

- [ ] **Step 3: Edit the prompt**

In `src/repro/implementer.py`, in `IMPLEMENT_INSTRUCTIONS`, replace this exact fragment:

```python
    "The program must finish within about 90 seconds on a laptop CPU — choose "
    "system sizes, grid resolutions, and realization counts accordingly, and "
    "prefer analytic or deterministic numerical methods over brute-force "
    "simulation when the recipe permits. "
```

with:

```python
    "The program must finish within about 300 seconds on a laptop CPU — choose "
    "system sizes, grid resolutions, and realization counts accordingly. "
    "Stochastic Monte-Carlo simulation converges slowly and risks timing out; "
    "prefer analytic or deterministic fixed-point / numerical solutions, and only "
    "if simulation is unavoidable, verify convergence before increasing size. "
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_implementer.py -v`
Expected: PASS (new test + existing implementer tests). Then `.venv/bin/pytest tests/test_implementer_blinding.py -q` to confirm blinding tests still pass.

- [ ] **Step 5: Commit**

```bash
git add src/repro/implementer.py tests/test_implementer.py
git commit -m "feat: implementer prompt 300s wall-time + deterministic-method steering"
```

---

### Task 5: CLAUDE.md note + full verification

**Files:**
- Modify: `CLAUDE.md`

- [ ] **Step 1: Run the entire suite**

Run: `.venv/bin/pytest -q`
Expected: PASS (all). If anything fails, STOP and report BLOCKED.

- [ ] **Step 2: Update CLAUDE.md**

In `CLAUDE.md`, find the "Anti-gaming invariants" section. After invariant **2. Echo critic** (the bullet ending "...Zero-valued results are never flagged — `0` literals are ubiquitous."), add a new paragraph right after that numbered list item (keep the existing numbered items unchanged):

```markdown
Separately from the anti-gaming critics, `critic.find_collapsed_outputs` is a non-scoring repair aid: when ≥2 distinct output keys hold the same non-zero value (distinct quantities collapsed onto one computation), the orchestrator appends a blind-safe hint ("compute each separately: …") to the repair feedback — it never affects scoring (the verifier already fails wrong values) and names only keys (no target values). The bench execution budget is 300s per attempt, 7 repair iterations, 2400s loop budget (see `BenchConfig` / the `bench run` CLI defaults), and the implementer is steered toward deterministic methods to avoid timeouts.
```

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: CLAUDE.md note on anti-collapse critic + raised execution budget"
```

---

## Verification (operational, after merge — costly)

dev-70 re-run. The implementer prompt changed → reproduce re-runs (cassette miss); the recipe stage is unchanged so recipes replay free. Keep `paperdoc.json`/`recipe.json`/`gate.json`/`claims_review.json`; reset `reproduce_result.json`/`final_artifact.json`/`repro/`/`status.json` per paper under `runs/bench_dev/`:

```bash
.venv/bin/repro bench run --split dev
.venv/bin/repro bench report --bench-dir runs/bench_dev --format json > runs/bench_dev/report_iter12.json
```

Compare vs `runs/bench_dev/report_iter11_definition.json`: did timeout attempts and execution-class final failures drop? did the collapse papers (e.g. 1106.4128, 0907.1182) recover distinct values / higher partial credit? change in reproduced/acceptable/mean score; report cost. Note: 300s timeout × 7 iterations makes this run substantially slower and costlier than iter11.

## Notes for the implementer
- `find_collapsed_outputs` is FEEDBACK-ONLY: never pass it to `verify(...)`, never let it change score/verdict/failure_class.
- Zero and non-finite values are exempt from collapse detection (cf. the echo critic's zero exemption).
- The `build_parser()` extraction must be behavior-preserving — only relocate the parser construction and change the three bench-run defaults; do not alter any other argument.
- Do NOT change the echo critic, output contract, or executor isolation. The only executor change is the default timeout value.
