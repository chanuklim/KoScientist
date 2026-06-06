# Reproduction Engine — Plan 3: Orchestrator & 닫힌 수리 루프 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 사람이 검토한 `ReproductionRecipe`를 받아 implement→execute→verify를 돌리고, 실패하면 실패 종류별 피드백으로 코드를 자동 수리하며 예산(반복·시간) 안에서 반복하는 Orchestrator와 `repro reproduce` CLI를 구축한다.

**Architecture:** 기존 모듈(implementer/executor/verifier)을 라이브러리로 호출하는 닫힌 루프. 각 시도마다 `implement_recipe`(이번에 feedback 인자 추가) → `LocalSubprocessExecutor.run` → `verify`. 실패는 종류별로 분류(runtime_error/numeric_mismatch/timeout/infra_error)하고, 직전 코드 + 실패 상세를 피드백 문자열로 만들어 다음 implement 호출에 환류한다. 예산(`max_iterations`, `max_wall_time_s`) 소진 시 정직하게 partial/failed/unreproducible로 종료하고 attempt log를 남긴다. LLM 호출은 기존 `LLMClient` 인터페이스 뒤에 있어 테스트는 `FakeClient`로 결정론적.

**Tech Stack:** Python 3.11+, pydantic v2, pytest. 기존 repro 패키지(Plan 1/2/2b) 위에 얹는다.

상세 설계 근거: [스펙 문서](../specs/2026-06-05-stem-paper-reproduction-agent-design.md) · 선행: [Plan 1](2026-06-05-reproduction-engine-plan1-deterministic-core.md) · [Plan 2](2026-06-06-reproduction-engine-plan2-llm-ingest-recipe.md) · [Plan 2b](2026-06-06-reproduction-engine-plan2b-implementer.md)

---

## 범위

- **입력**: (사람 검토를 거친) `ReproductionRecipe`. PDF→recipe는 Plan 2의 ingest+extract + 사람 검토 체크포인트가 담당하므로, Orchestrator의 진입점은 recipe다. 시드 논문 end-to-end는 "ingest+extract(라이브) → 검토 → reproduce"로 완성된다.
- **수리 대상**: 스펙의 실패 클래스 B(구현 버그)·C(수치 불일치)·D(인프라). 클래스 A(추출 모호)는 사람 검토 단계이므로 범위 밖.
- **자율성**: 예산 내 완전 자율 수리 + 종료 시 attempt log 제출 (스펙 결정 사항).

## File Structure

```
AIScientist/
  src/repro/
    schemas.py        # MODIFY: add Budget, Attempt, ReproduceResult
    implementer.py    # MODIFY: implement_recipe gains optional feedback= param
    orchestrator.py   # NEW: reproduce(...) closed repair loop + _build_repair_feedback + _classify
    cli.py            # MODIFY: add `reproduce` subcommand (+ empty target_claims guard)
  tests/
    test_orchestrator_schemas.py  # NEW
    test_implementer_feedback.py  # NEW
    test_orchestrator.py          # NEW (deterministic FakeClient repair loop)
    test_cli_reproduce.py         # NEW
```

---

## Task 1: 오케스트레이션 스키마 (Budget, Attempt, ReproduceResult)

**Files:**
- Modify: `src/repro/schemas.py`
- Test: `tests/test_orchestrator_schemas.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_orchestrator_schemas.py`:
```python
from repro.schemas import Attempt, Budget, ReproduceResult


def test_budget_defaults():
    b = Budget()
    assert b.max_iterations == 5
    assert b.max_wall_time_s == 600.0


def test_attempt_roundtrip():
    a = Attempt(index=0, exec_status="ok", verdict_status="failed", score=0.0, failure_class="numeric_mismatch")
    loaded = Attempt.model_validate_json(a.model_dump_json())
    assert loaded == a
    assert loaded.repair_feedback == ""


def test_reproduce_result_defaults_and_roundtrip():
    r = ReproduceResult(status="failed")
    assert r.attempts == []
    assert r.final_verdict is None
    assert r.final_artifact is None
    assert r.iterations_used == 0
    loaded = ReproduceResult.model_validate_json(r.model_dump_json())
    assert loaded == r


def test_attempt_failure_class_is_constrained():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Attempt(index=0, exec_status="ok", verdict_status="failed", score=0.0, failure_class="bogus")
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_orchestrator_schemas.py -v`
Expected: FAIL (`ImportError: cannot import name 'Budget'`)

- [ ] **Step 3: `src/repro/schemas.py` 끝에 추가** (기존 모델 유지; `BaseModel`, `Field`, `Literal`, `Optional`은 이미 import됨; `CodeArtifact`/`Verdict`는 같은 파일에 정의됨):
```python
class Budget(BaseModel):
    max_iterations: int = 5
    max_wall_time_s: float = 600.0


class Attempt(BaseModel):
    index: int
    exec_status: str       # mirrors ExecutionResult.status
    verdict_status: str    # mirrors Verdict.status
    score: float
    failure_class: Literal["none", "runtime_error", "numeric_mismatch", "timeout", "infra_error"]
    repair_feedback: str = ""  # trimmed copy of the feedback handed to the NEXT attempt


class ReproduceResult(BaseModel):
    status: Literal["reproduced", "partial", "failed", "unreproducible"]
    attempts: list[Attempt] = Field(default_factory=list)
    final_verdict: Optional[Verdict] = None
    final_artifact: Optional[CodeArtifact] = None
    iterations_used: int = 0
    stop_reason: str = ""  # "reproduced" | "budget_iterations" | "budget_time"
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_orchestrator_schemas.py -v` → PASS (4 passed)
Run: `.venv/bin/pytest -q` → 전체 PASS (74 + 4 = 78)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/schemas.py tests/test_orchestrator_schemas.py
git commit -m "feat: add Budget, Attempt, ReproduceResult orchestration schemas"
```
End the commit message with:
```
Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
```

---

## Task 2: implement_recipe 수리 피드백 지원

**Files:**
- Modify: `src/repro/implementer.py`
- Test: `tests/test_implementer_feedback.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_implementer_feedback.py`:
```python
import json

from repro.implementer import implement_recipe
from repro.llm import FakeClient
from repro.schemas import ReproductionRecipe, TargetClaim, Tolerance


def _recipe():
    return ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="rel", value=0.05))],
    )


def _impl_json():
    return json.dumps({"files": {"main.py": "pass"}, "entrypoint": "python main.py", "deps": [], "gpu": False})


def test_feedback_none_omits_feedback_section():
    fake = FakeClient([_impl_json()])
    implement_recipe(_recipe(), fake)  # no feedback
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "PREVIOUS ATTEMPT FEEDBACK" not in blob


def test_feedback_is_appended_when_provided():
    fake = FakeClient([_impl_json()])
    implement_recipe(_recipe(), fake, feedback="it printed 2.0 but target is 1.0")
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "PREVIOUS ATTEMPT FEEDBACK" in blob
    assert "it printed 2.0 but target is 1.0" in blob
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_implementer_feedback.py -v`
Expected: FAIL (`test_feedback_is_appended_when_provided` — feedback not in prompt; or TypeError on unexpected `feedback` kwarg)

- [ ] **Step 3: `src/repro/implementer.py`의 `implement_recipe`를 교체:**
```python
def implement_recipe(recipe: ReproductionRecipe, llm: LLMClient, *, feedback: str | None = None) -> CodeArtifact:
    output_keys = [c.key for c in recipe.target_claims]
    keys_text = ", ".join(output_keys) or "(no target claims)"
    instructions = IMPLEMENT_INSTRUCTIONS.replace("__KEYS__", keys_text)
    text = instructions + recipe.model_dump_json(indent=2)
    if feedback:
        text += "\n\nPREVIOUS ATTEMPT FEEDBACK (fix these issues):\n" + feedback
    user_parts = [{"type": "text", "text": text}]

    out = complete_model(llm, IMPLEMENT_SYSTEM, user_parts, ImplementerOutput)
    return CodeArtifact(
        files=out.files,
        entrypoint=out.entrypoint,
        env_spec=EnvSpec(deps=out.deps, gpu=out.gpu),
        output_keys=output_keys,  # invariant: enforced from claims, never trusted to the LLM
    )
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_implementer_feedback.py -v` → PASS (2 passed)
Run: `.venv/bin/pytest -q` → 전체 PASS (78 + 2 = 80). 기존 implementer 테스트(피드백 없이 호출)도 그대로 통과해야 한다.

- [ ] **Step 5: 커밋**
```bash
git add src/repro/implementer.py tests/test_implementer_feedback.py
git commit -m "feat: implement_recipe accepts optional repair feedback"
```
End with the Co-Authored-By line.

---

## Task 3: Orchestrator (reproduce 닫힌 수리 루프)

**Files:**
- Create: `src/repro/orchestrator.py`
- Test: `tests/test_orchestrator.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_orchestrator.py`:
```python
import json
import sys

from repro.executor import LocalSubprocessExecutor
from repro.llm import FakeClient
from repro.orchestrator import reproduce
from repro.schemas import Budget, ReproductionRecipe, TargetClaim, Tolerance


def _recipe():
    return ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01))],
    )


def _impl(value=None, raise_it=False):
    """An ImplementerOutput JSON whose program writes {'x': value} or raises."""
    if raise_it:
        body = "raise SystemExit(1)\n"
    else:
        body = (
            "import json, os\n"
            f"open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({{'x': {value}}}))\n"
        )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})


class _Clock:
    def __init__(self, values):
        self.values = list(values)
        self.i = 0

    def __call__(self):
        v = self.values[min(self.i, len(self.values) - 1)]
        self.i += 1
        return v


def test_reproduce_succeeds_first_try(tmp_path):
    llm = FakeClient([_impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.iterations_used == 1
    assert len(res.attempts) == 1
    assert res.attempts[0].failure_class == "none"
    assert res.stop_reason == "reproduced"
    assert res.final_artifact is not None


def test_reproduce_repairs_numeric_mismatch_then_succeeds(tmp_path):
    llm = FakeClient([_impl(value=2.0), _impl(value=1.0)])  # wrong, then right
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.iterations_used == 2
    assert res.attempts[0].failure_class == "numeric_mismatch"
    assert "target" in res.attempts[0].repair_feedback.lower()  # feedback was recorded


def test_reproduce_repairs_runtime_error_then_succeeds(tmp_path):
    llm = FakeClient([_impl(raise_it=True), _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.attempts[0].failure_class == "runtime_error"


def test_reproduce_exhausts_iteration_budget(tmp_path):
    llm = FakeClient([_impl(value=9.0)] * 3)  # always wrong
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=3))
    assert res.status == "failed"
    assert res.iterations_used == 3
    assert res.stop_reason == "budget_iterations"
    assert res.final_verdict is not None


def test_reproduce_stops_on_time_budget(tmp_path):
    llm = FakeClient([_impl(value=9.0)])  # one attempt then time runs out
    clock = _Clock([0.0, 0.0, 1000.0])  # start, iter0 check, iter1 check (over budget)
    res = reproduce(
        _recipe(), llm, LocalSubprocessExecutor(), tmp_path,
        budget=Budget(max_iterations=5, max_wall_time_s=10.0), monotonic=clock,
    )
    assert res.stop_reason == "budget_time"
    assert res.iterations_used == 1
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.orchestrator'`)

- [ ] **Step 3: 구현** `src/repro/orchestrator.py`:
```python
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Optional

from .executor import Executor
from .implementer import implement_recipe
from .llm import LLMClient
from .schemas import (
    Attempt,
    Budget,
    CodeArtifact,
    ExecutionResult,
    ReproduceResult,
    ReproductionRecipe,
    Verdict,
)
from .verifier import verify

_FEEDBACK_LOG_CHARS = 500


def _classify(result: ExecutionResult, verdict: Verdict) -> str:
    if result.status == "ok":
        return "none" if verdict.status == "reproduced" else "numeric_mismatch"
    return result.status  # runtime_error | timeout | infra_error


def _build_repair_feedback(artifact: CodeArtifact, result: ExecutionResult, verdict: Verdict) -> str:
    prev_code = "\n\n".join(f"# FILE: {path}\n{content}" for path, content in artifact.files.items())
    header = "Your previous attempt did not reproduce the target results. The code you wrote was:\n" + prev_code
    if result.status != "ok":
        diag = f"\n\nIt failed to run (status={result.status}). stderr (tail):\n{result.logs.stderr[-2000:]}"
    else:
        rows = [
            f"- {cv.key}: target={cv.target}, produced={cv.produced} ({'OK' if cv.passed else 'MISMATCH'})"
            for cv in verdict.per_claim
        ]
        diag = "\n\nIt ran but these results did not match within tolerance:\n" + "\n".join(rows)
    return (
        header
        + diag
        + "\n\nFix the code so every target value matches. Keep the output contract: write a JSON "
        "object to $REPRO_RESULTS_PATH with exactly the same keys (numeric values)."
    )


def reproduce(
    recipe: ReproductionRecipe,
    llm: LLMClient,
    executor: Executor,
    work_dir,
    *,
    budget: Optional[Budget] = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> ReproduceResult:
    budget = budget or Budget()
    work_dir = Path(work_dir)

    attempts: list[Attempt] = []
    feedback: Optional[str] = None
    final_artifact: Optional[CodeArtifact] = None
    last_verdict: Optional[Verdict] = None
    best_verdict: Optional[Verdict] = None  # best among attempts that actually ran
    stop_reason = "budget_iterations"
    start = monotonic()

    for i in range(budget.max_iterations):
        if monotonic() - start > budget.max_wall_time_s:
            stop_reason = "budget_time"
            break

        artifact = implement_recipe(recipe, llm, feedback=feedback)
        final_artifact = artifact
        result = executor.run(artifact, work_dir / f"attempt_{i}")
        verdict = verify(result, recipe.target_claims)
        last_verdict = verdict

        attempt = Attempt(
            index=i,
            exec_status=result.status,
            verdict_status=verdict.status,
            score=verdict.score,
            failure_class=_classify(result, verdict),
        )
        attempts.append(attempt)

        if verdict.status == "reproduced":
            return ReproduceResult(
                status="reproduced",
                attempts=attempts,
                final_verdict=verdict,
                final_artifact=artifact,
                iterations_used=len(attempts),
                stop_reason="reproduced",
            )

        if result.status == "ok" and (best_verdict is None or verdict.score > best_verdict.score):
            best_verdict = verdict

        feedback = _build_repair_feedback(artifact, result, verdict)
        attempt.repair_feedback = feedback[:_FEEDBACK_LOG_CHARS]

    if best_verdict is not None:
        status = best_verdict.status  # partial or failed (an attempt ran but did not reproduce)
    else:
        status = "unreproducible"  # no attempt ever executed successfully

    return ReproduceResult(
        status=status,
        attempts=attempts,
        final_verdict=last_verdict,
        final_artifact=final_artifact,
        iterations_used=len(attempts),
        stop_reason=stop_reason,
    )
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v` → PASS (5 passed)
Run: `.venv/bin/pytest -q` → 전체 PASS (80 + 5 = 85)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/orchestrator.py tests/test_orchestrator.py
git commit -m "feat: add reproduce orchestrator with failure-routed repair loop"
```
End with the Co-Authored-By line.

## Context (Task 3)
`reproduce` is the closed loop. Each attempt runs in `work_dir/attempt_<i>` (its own run dir, so artifacts are inspectable per attempt). `_classify` maps (ExecutionResult, Verdict) to a failure class; `_build_repair_feedback` packages the previous code + the concrete failure (stderr for crashes, per-claim target/produced diffs for numeric mismatches) and hands it to the next `implement_recipe(..., feedback=...)`. The budget bounds both iteration count and wall time (`monotonic` is injectable for deterministic time-budget tests). On exhaustion the honest status is the best executed verdict (partial/failed), or `unreproducible` if no attempt ever ran. The attempt log records the failure class + a trimmed feedback copy per attempt — no silent tolerance widening, no fabricated success.

---

## Task 4: CLI `reproduce` 커맨드 (+ 빈 target_claims 가드)

**Files:**
- Modify: `src/repro/cli.py`
- Test: `tests/test_cli_reproduce.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_cli_reproduce.py`:
```python
import json
import sys

from repro.cli import main
from repro.llm import FakeClient
from repro.schemas import ReproduceResult


def _recipe_json(with_claim=True):
    claims = [{"key": "x", "value": 1.0, "tolerance": {"type": "abs", "value": 0.01}}] if with_claim else []
    return json.dumps({
        "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
        "target_claims": claims, "assumptions": [], "confidence": {},
    })


def _impl(value):
    body = (
        "import json, os\n"
        f"open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({{'x': {value}}}))\n"
    )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})


def test_reproduce_success_returns_zero_and_saves_result(tmp_path):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json())
    rc = main(
        ["reproduce", "--recipe", str(recipe), "--run-id", "r1", "--runs-dir", str(tmp_path / "runs")],
        llm=FakeClient([_impl(2.0), _impl(1.0)]),  # repair then succeed
    )
    assert rc == 0
    saved = ReproduceResult.model_validate_json((tmp_path / "runs" / "r1" / "reproduce_result.json").read_text())
    assert saved.status == "reproduced"
    assert (tmp_path / "runs" / "r1" / "final_artifact.json").exists()


def test_reproduce_failure_returns_one(tmp_path):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json())
    rc = main(
        ["reproduce", "--recipe", str(recipe), "--run-id", "r2", "--runs-dir", str(tmp_path / "runs"),
         "--max-iterations", "2"],
        llm=FakeClient([_impl(9.0), _impl(9.0)]),  # always wrong
    )
    assert rc == 1


def test_reproduce_empty_target_claims_returns_exit_2(tmp_path, capsys):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json(with_claim=False))
    rc = main(
        ["reproduce", "--recipe", str(recipe), "--run-id", "r3", "--runs-dir", str(tmp_path / "runs")],
        llm=FakeClient([_impl(1.0)]),
    )
    assert rc == 2
    assert "no target_claims" in capsys.readouterr().err


def test_reproduce_missing_recipe_returns_exit_2(tmp_path, capsys):
    rc = main(
        ["reproduce", "--recipe", str(tmp_path / "nope.json"), "--run-id", "r4", "--runs-dir", str(tmp_path / "runs")],
        llm=FakeClient([_impl(1.0)]),
    )
    assert rc == 2
    assert "not found" in capsys.readouterr().err
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_cli_reproduce.py -v`
Expected: FAIL (`argument cmd: invalid choice: 'reproduce'`)

- [ ] **Step 3: `src/repro/cli.py` 수정 (3개 편집). 먼저 파일을 읽어라.**

3a. import에 orchestrator와 Budget를 추가. 현재 import 블록의 `from .implementer import implement_recipe` 아래에 추가하고, schemas import에 `Budget`를 추가:
```python
from .implementer import implement_recipe
from .ingestor import ingest_pdf
from .orchestrator import reproduce
from .recipe_extractor import extract_recipe
from .runstore import RunStore
from .schemas import Budget, CodeArtifact, PaperDoc, ReproductionRecipe, TargetClaim
```

3b. 다른 cmd_* 핸들러들과 같은 영역(예: `cmd_implement` 아래)에 추가:
```python
def cmd_reproduce(args: argparse.Namespace, llm=None) -> int:
    llm = llm or _build_llm()
    try:
        recipe = ReproductionRecipe.model_validate_json(Path(args.recipe).read_text())
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: invalid recipe: {exc}", file=sys.stderr)
        return 2
    if not recipe.target_claims:
        print("error: recipe has no target_claims to reproduce", file=sys.stderr)
        return 2

    store = RunStore(Path(args.runs_dir))
    work_dir = store.run_dir(args.run_id)
    executor = LocalSubprocessExecutor(timeout_s=args.timeout)
    budget = Budget(max_iterations=args.max_iterations, max_wall_time_s=args.max_wall_time)

    result = reproduce(recipe, llm, executor, work_dir, budget=budget)

    store.save(args.run_id, "reproduce_result", result)
    if result.final_artifact is not None:
        store.save(args.run_id, "final_artifact", result.final_artifact)
    print(
        f"status={result.status} iterations={result.iterations_used} "
        f"stop_reason={result.stop_reason} score={result.final_verdict.score if result.final_verdict else 0.0:.2f}"
    )
    for a in result.attempts:
        print(f"  attempt {a.index}: exec={a.exec_status} verdict={a.verdict_status} ({a.failure_class})")
    return 0 if result.status == "reproduced" else 1
```

3c. `main()`에서 `implement` 서브파서 등록 아래에 `reproduce` 서브파서를 추가:
```python
    rp = sub.add_parser("reproduce", help="closed-loop: implement -> run -> verify -> repair, within a budget")
    rp.add_argument("--recipe", required=True, help="path to the ReproductionRecipe JSON")
    rp.add_argument("--run-id", dest="run_id", default="run1")
    rp.add_argument("--runs-dir", dest="runs_dir", default="runs")
    rp.add_argument("--max-iterations", dest="max_iterations", type=int, default=5, help="repair attempts (default: 5)")
    rp.add_argument("--max-wall-time", dest="max_wall_time", type=float, default=600.0, help="total budget seconds (default: 600)")
    rp.add_argument("--timeout", type=float, default=60.0, help="per-attempt executor timeout seconds (default: 60)")
    rp.set_defaults(func=cmd_reproduce)
```
(기존 `args = parser.parse_args(argv)` / `return args.func(args, llm)` 는 그대로 둔다.)

- [ ] **Step 4: 테스트 통과 + 전체 스위트 + CLI**

Run: `.venv/bin/pytest tests/test_cli_reproduce.py -v` → PASS (4 passed)
Run: `.venv/bin/pytest -q` → 전체 PASS (85 + 4 = 89)
Run: `.venv/bin/repro --help` → verify / ingest / extract-recipe / implement / reproduce 다섯 서브커맨드 표시

- [ ] **Step 5: 커밋**
```bash
git add src/repro/cli.py tests/test_cli_reproduce.py
git commit -m "feat: add reproduce CLI command closing the PDF-to-verdict loop"
```
End with the Co-Authored-By line.

## Context (Task 4)
`cmd_reproduce` mirrors the other LLM commands (lazy `_build_llm`, exit-2 on missing/invalid recipe). It adds the empty-`target_claims` guard (a from-scratch reproduction with nothing to check is a user error, not a run). It runs the orchestrator, persists `reproduce_result.json` + `final_artifact.json` under `runs/<run_id>/` (per-attempt run dirs live in `attempt_<i>/`), prints a one-line status + per-attempt log, and returns 0 iff reproduced.

---

## Done Criteria (Plan 3)
- `.venv/bin/pytest`가 전부 통과한다 (이전 74 + Plan 3의 15 = 89).
- `reproduce`가 닫힌 수리 루프를 돌린다: 성공 시 즉시 종료, 실패 시 종류별 피드백으로 재구현, 예산 소진 시 정직한 partial/failed/unreproducible + attempt log.
- 수리 루프가 결정론적으로 검증된다(FakeClient: 틀림→수리→맞음, runtime_error→수리, 예산 소진).
- `repro reproduce --recipe recipe.json` 가 `reproduce_result.json` + `final_artifact.json`을 남기고 reproduced면 exit 0.
- 빈 target_claims는 exit 2로 거부된다.

## 시드 논문 end-to-end (수동, 라이브)
계획 구현 후, 라이브로 한 번 완주를 시도한다(실 LLM, CI 아님):
1. (이미 보유) `runs/seed1/recipe.json` — 라이브 추출 + 사람 검토를 거친 단일 타깃(`critical_occupation_probability ≈ 0.17`).
2. `.venv/bin/repro reproduce --recipe runs/seed1/recipe.json --run-id seed1_repro --max-iterations 5`
3. `runs/seed1_repro/reproduce_result.json`의 status·attempt log를 검토. `reproduced`면 생성함수 자기일관식 구현이 q_c≈0.17(±0.02)을 맞춘 것. 아니면 attempt log로 어디서 막혔는지 분석 → recipe 보강 or Implementer 프롬프트 개선의 다음 학습 루프.

## 다음 단계 (이 플랜 범위 밖)
- 클래스 A(추출 모호) 수리: reproduce 실패가 recipe 결함에서 비롯될 때 extract 단계로 되돌리는 상위 루프.
- 의존성 자동 설치 executor(Docker/venv) — recipe deps가 현재 환경에 없을 때.
- 시드 골든 recipe/artifact를 회귀 픽스처로 승격, 추가 시드 논문으로 벤치마크 확장.
