# Reproduction Engine — Plan 4: Anti-Gaming & 격리 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 검증을 게이밍 불가능하게 만든다 — Implementer에게 정답(target 값·tolerance)을 숨기고(blind verification), 수리 피드백에서 정답 누출을 제거하고, 생성 코드가 정답을 하드코딩(echo)하면 reproduced를 거부하며, 생성 코드가 비밀(API 키 등)에 접근하지 못하게 executor 환경을 화이트리스트로 잠근다.

**Architecture:** 네 개의 독립적 방어층. (1) `implementer.py`가 recipe를 "블라인드" 직렬화 — target_claims에서 value/tolerance를 제거하고, parameters/assumptions 등에 재진술된 정답 토큰도 스크럽. (2) `orchestrator.py`의 수리 피드백이 target 값을 절대 포함하지 않음(모델 자신의 produced 값과 합/불만). (3) 새 모듈 `critic.py`가 산출값이 소스의 리터럴 상수와 일치하는지 AST 기반 검사 — 일치하면 orchestrator가 reproduced 승격을 거부하고 `suspected_hardcode`로 기록 후 루프 계속. (4) `executor.py`가 자식 프로세스 env를 최소 화이트리스트로 제한. 전부 결정론적 테스트(FakeClient, 실제 subprocess).

**Tech Stack:** Python 3.11+, 표준 라이브러리 `ast`/`re`/`math`, pydantic v2, pytest. 기존 repro 패키지 위에 얹는다.

검토 배경: 라이브 시드 실행 검토에서 발견한 G1(타깃 누출 — 게이밍 가능 검증)·G2(env 비밀 노출). 선행: [Plan 1](2026-06-05-reproduction-engine-plan1-deterministic-core.md) · [Plan 2](2026-06-06-reproduction-engine-plan2-llm-ingest-recipe.md) · [Plan 2b](2026-06-06-reproduction-engine-plan2b-implementer.md) · [Plan 3](2026-06-06-reproduction-engine-plan3-orchestrator.md)

---

## 설계 노트 (승인된 방향에서의 두 가지 정제)

1. **수리 피드백은 방향성 없이 합/불만.** 방향("너무 큼/작음")은 반복당 1비트를 누출해 5회 반복이면 이진탐색으로 ±0.02 tolerance에 도달할 수 있다. 합/불만 주면 모델은 숫자를 튜닝할 수 없고 계산 자체를 재유도해야 한다 — "값을 맞추는 게 아니라 계산을 맞춰라"는 철학과 일치. 트레이드오프: 정직한 수치 버그의 수리 난도가 올라간다(허용).
2. **섭동 critic 대신 echo critic.** 파라미터 섭동 검사는 생성 코드가 파라미터를 외부 주입받는 계약이 필요해 변경이 크다. MVP는 "produced 값이 소스코드에 (준)정확한 숫자 리터럴로 존재하면 의심" 검사로 충분히 게으른 게이밍·스텁 코드를 잡는다. 결정론적이고 LLM 호출이 없다.

**알려진 잔여 위험 (의도적 수용, 문서화):**
- 스윕 공격: 모델이 시도마다 다른 값을 "찍어" 5회 안에 tolerance 구간을 맞출 확률은 0이 아님(예: [0,1]에서 ±0.02면 시도당 ~4%). holdout+echo critic으로 비용을 크게 올리는 것이 목표이며 완전 차단은 아님.
- 스크럽 한계: "0.17"의 정확 토큰은 마스킹하지만 패러프레이즈("17%", "qc_017" 같은 이름 내 변형)는 못 잡는다. 추출기 프롬프트에 "결과 값을 target_claims 외부에 재진술하지 말라"를 추가해 원천에서 줄인다.
- echo critic 오탐: produced 값이 우연히 코드의 정당한 리터럴(파라미터 등)과 정확히 일치하면 오탐. 물리 계산 결과가 파라미터와 부동소수점까지 일치할 확률은 매우 낮음(허용).
- 과잉 스크럽: 정당한 입력 파라미터가 우연히 target 값과 같은 토큰이면 함께 마스킹된다. 누출보다 과잉 은닉 쪽으로 치우치는 안전한 오류(허용).

## File Structure

```
AIScientist/
  src/repro/
    executor.py       # MODIFY: env whitelist (비밀 차단)
    implementer.py    # MODIFY: blinded recipe 직렬화 + 스크럽 + 프롬프트 보강
    recipe_extractor.py # MODIFY: "결과 값 재진술 금지" 프롬프트 한 줄
    orchestrator.py   # MODIFY: 누출 없는 피드백 + echo critic 통합 + 상태 로직
    critic.py         # NEW: find_echoed_outputs(artifact, produced) -> [keys]
    schemas.py        # MODIFY: Attempt.failure_class에 "suspected_hardcode" 추가
  tests/
    test_executor.py            # MODIFY: 비밀 미상속 테스트 추가
    test_implementer_blinding.py # NEW
    test_orchestrator.py        # MODIFY: 스텁을 '계산하는' 형태로 교체 + 피드백/critic 테스트
    test_critic.py              # NEW
    test_cli_reproduce.py       # MODIFY: 스텁 교체
```

현재 스위트: 92 passed. 완료 시: 104 passed (T1 +1, T2 +3, T3 +1, T4 +5, T5 +2).

---

## Task 1: Executor env 화이트리스트 (비밀 차단)

**Files:**
- Modify: `src/repro/executor.py`
- Test: `tests/test_executor.py`

- [ ] **Step 1: 실패하는 테스트 작성** — `tests/test_executor.py` 끝에 추가:
```python
def test_secrets_are_not_inherited_by_generated_code(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-do-not-leak")
    body = (
        "import json, os\n"
        "leaked = 1.0 if os.environ.get('OPENAI_API_KEY') else 0.0\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'leaked': leaked}))\n"
    )
    art = _artifact(body, output_keys=["leaked"])
    res = LocalSubprocessExecutor().run(art, tmp_path)
    assert res.status == "ok"
    assert res.produced == {"leaked": 0.0}  # the child must NOT see parent secrets
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_executor.py::test_secrets_are_not_inherited_by_generated_code -v`
Expected: FAIL (`assert {'leaked': 1.0} == {'leaked': 0.0}` — 현재는 env 전체 상속)

- [ ] **Step 3: 구현** — `src/repro/executor.py`에서 모듈 상단(import 아래)에 화이트리스트 상수를 추가하고, `run()`의 env 구성 두 줄을 교체:

추가 (모듈 레벨, `_resolve_entrypoint` 정의 위):
```python
# Generated code is untrusted: only these parent env vars are passed through.
# Everything else (API keys from .env, tokens, etc.) is withheld.
_ENV_WHITELIST = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL")
```

`run()` 안에서 기존:
```python
            env = dict(os.environ)
            env["REPRO_RESULTS_PATH"] = str(results_path)
```
을 다음으로 교체:
```python
            env = {k: os.environ[k] for k in _ENV_WHITELIST if k in os.environ}
            env["REPRO_RESULTS_PATH"] = str(results_path)
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_executor.py -v` → PASS (10 passed)
Run: `.venv/bin/pytest -q` → 93 passed

- [ ] **Step 5: 커밋**
```bash
git add src/repro/executor.py tests/test_executor.py
git commit -m "security: executor passes only whitelisted env vars to generated code"
```
End the commit message with:
```
Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
```

## Context (Task 1)
G2 수정. `load_dotenv()`가 OPENAI_API_KEY 등을 process env에 올리므로, `dict(os.environ)` 상속은 LLM 생성(신뢰 불가) 코드에 비밀을 그대로 노출했다. 화이트리스트(PATH/HOME/TMPDIR/LANG/LC_AL L + REPRO_RESULTS_PATH)만 통과시킨다. entrypoint는 `_resolve_entrypoint`가 절대경로 인터프리터로 바꾸므로 PATH 축소의 영향 없음.

---

## Task 2: Implementer 블라인딩 (target 값·tolerance 숨김 + 재진술 스크럽)

**Files:**
- Modify: `src/repro/implementer.py`
- Modify: `src/repro/recipe_extractor.py` (프롬프트 한 줄)
- Test: `tests/test_implementer_blinding.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_implementer_blinding.py`:
```python
import json

from repro.implementer import implement_recipe
from repro.llm import FakeClient
from repro.schemas import ReproductionRecipe, TargetClaim, Tolerance


def _impl_json():
    return json.dumps({"files": {"main.py": "pass"}, "entrypoint": "python main.py", "deps": [], "gpu": False})


def _blob(fake):
    _, parts = fake.calls[0]
    return " ".join(p.get("text", "") for p in parts if p["type"] == "text")


def test_prompt_withholds_target_values_and_tolerances():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(key="qc", value=0.7317, units="", tolerance=Tolerance(type="abs", value=0.0421), source="Fig 2")
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "qc" in blob and "Fig 2" in blob   # key/source는 전달된다
    assert "0.7317" not in blob               # 정답 값은 절대 전달되지 않는다
    assert "0.0421" not in blob               # tolerance도 전달되지 않는다
    assert "withheld" in blob                 # 블라인드 검증임을 모델에게 알린다


def test_prompt_scrubs_value_restated_outside_claims():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        assumptions=["the reported threshold 0.7317 is taken from the text"],
        target_claims=[TargetClaim(key="qc", value=0.7317, tolerance=Tolerance(type="abs", value=0.02))],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "0.7317" not in blob               # 다른 필드에 재진술된 정답도 마스킹
    assert "[withheld]" in blob


def test_scrub_does_not_corrupt_other_numbers():
    # 10.5는 0.5를 부분 문자열로 포함하지만 토큰 경계 덕에 손상되면 안 된다
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="uses cutoff 10.5 in the sum",
        target_claims=[TargetClaim(key="qc", value=0.5, tolerance=Tolerance(type="abs", value=0.01))],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "10.5" in blob                     # 무관한 숫자는 그대로
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_implementer_blinding.py -v`
Expected: FAIL (현재는 recipe 전체가 직렬화되어 "0.7317"이 prompt에 존재)

- [ ] **Step 3: 구현** — `src/repro/implementer.py` 수정 3곳:

3a. import에 `json`, `re` 추가:
```python
from __future__ import annotations

import json
import re

from pydantic import BaseModel, Field
```

3b. `IMPLEMENT_INSTRUCTIONS`의 `"Write the results to that file (do not only print them). Output JSON only.\n\n"` 문장 앞에 다음 문장을 삽입 (키 나열 문장 바로 뒤):
```python
    "The expected numeric results are withheld for blind verification — you are NOT "
    "given them and must COMPUTE each value from the governing model and numerical "
    "method. Never guess or hardcode result values. "
```

3c. `implement_recipe` 위에 블라인더를 추가하고, 함수 본문의 `recipe.model_dump_json(indent=2)`를 `_blinded_recipe_json(recipe)`로 교체:
```python
def _blinded_recipe_json(recipe: ReproductionRecipe) -> str:
    """Serialize the recipe with target values withheld (blind verification).

    The implementer gets each claim's key/units/source (what to compute) but never
    the expected value or tolerance — otherwise the cheapest 'reproduction' is
    echoing the answer. Exact restatements of withheld values elsewhere in the
    recipe (parameters, assumptions, ...) are masked too."""
    data = recipe.model_dump()
    data["target_claims"] = [
        {"key": c.key, "units": c.units, "source": c.source} for c in recipe.target_claims
    ]
    text = json.dumps(data, indent=2, ensure_ascii=False)
    for c in recipe.target_claims:
        for token in {str(c.value), f"{c.value:g}"}:
            # token-boundary replace so 0.5 never corrupts 10.5
            text = re.sub(rf"(?<![\w.]){re.escape(token)}(?![\w.])", "[withheld]", text)
    return text
```
그리고 함수 본문:
```python
    text = instructions + _blinded_recipe_json(recipe)
```

3d. `src/repro/recipe_extractor.py`의 `EXTRACT_INSTRUCTIONS`에서 `"Choose a sensible numeric tolerance per claim."` 문장 뒤에 다음을 삽입:
```python
    "Never restate a target_claim's numeric value anywhere outside target_claims "
    "(not in parameters, inputs, assumptions, or names) — downstream verification is blind. "
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_implementer_blinding.py -v` → PASS (3 passed)
Run: `.venv/bin/pytest -q` → 96 passed (기존 implementer/recipe 테스트 포함 전체 통과 — 기존 테스트는 target 값을 prompt에서 assert하지 않으므로 깨지지 않는다)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/implementer.py src/repro/recipe_extractor.py tests/test_implementer_blinding.py
git commit -m "security: blind the implementer to target values and tolerances"
```
End with the Co-Authored-By line.

## Context (Task 2)
G1의 절반. 첫 라이브 recipe에서 parameters에 `reported_tau_for_qc_017` 같은 재진술이 실제로 있었으므로 target_claims만 비우는 것으론 부족 — 정확 토큰 스크럽 + 추출기 원천 차단을 병행한다. key/units/source는 "무엇을 계산할지"를 알려주므로 유지.

---

## Task 3: 누출 없는 수리 피드백 (합/불만, 정답·방향 없음)

**Files:**
- Modify: `src/repro/orchestrator.py`
- Test: `tests/test_orchestrator.py`

- [ ] **Step 1: 실패하는 테스트 작성** — `tests/test_orchestrator.py`에 추가하고 기존 테스트 1개 수정:

추가 (import에 `from repro.orchestrator import _build_repair_feedback, reproduce` 와 `from repro.schemas import CodeArtifact, ExecutionResult` 필요 — 기존 import 줄을 확장):
```python
def test_build_repair_feedback_withholds_target_values():
    artifact = CodeArtifact(files={"main.py": "code"}, entrypoint="x", output_keys=["x"])
    result = ExecutionResult(status="ok", produced={"x": 2.0})
    claims = [TargetClaim(key="x", value=1.2345, tolerance=Tolerance(type="abs", value=0.01))]
    from repro.verifier import verify
    fb = _build_repair_feedback(artifact, result, verify(result, claims))
    assert "2.0" in fb            # 모델 자신의 산출값은 알려준다
    assert "1.2345" not in fb     # 정답 값은 절대 누출하지 않는다
    assert "withheld" in fb       # 블라인드임을 명시
    assert "too high" not in fb and "too low" not in fb  # 방향도 누출하지 않는다
```

기존 `test_reproduce_repairs_numeric_mismatch_then_succeeds`의 마지막 assert를 교체:
```python
    assert res.attempts[0].failure_class == "numeric_mismatch"
    fb = res.attempts[0].repair_feedback
    assert "1.0" not in fb  # target(1.0)은 피드백(트림된 로그 사본)에 없어야 한다
```
(참고: 이 테스트의 produced는 2.0, target은 1.0. 스텁 코드가 Task 5에서 `0.5 + 0.5` 형태로 바뀌면 attempt0(value=2.0)의 코드 리터럴은 1.0이 되어 "1.0"이 코드 블록에 나타난다 — 그러므로 이 assert는 Task 5에서 `assert "target=1.0" not in fb`로 다시 조정한다. Task 3 시점에서는 스텁이 아직 `json.dumps({'x': 2.0})` 리터럴이므로 "1.0"은 코드에 없다.)

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v`
Expected: FAIL (현재 피드백은 `target=1.2345`를 포함)

- [ ] **Step 3: 구현** — `src/repro/orchestrator.py`의 `_build_repair_feedback`에서 `else:` 분기(수치 불일치)를 교체:

기존:
```python
    else:
        rows = [
            f"- {cv.key}: target={cv.target}, produced={cv.produced} ({'OK' if cv.passed else 'MISMATCH'})"
            for cv in verdict.per_claim
        ]
        diag = "\n\nIt ran but these results did not match within tolerance:\n" + "\n".join(rows)
```
교체:
```python
    else:
        # Blind repair: never reveal target values or direction (that would let the
        # model bisect to the answer). Only its own outputs + pass/fail per key.
        rows = [
            f"- {cv.key}: your code produced {cv.produced} ({'OK' if cv.passed else 'INCORRECT'})"
            for cv in verdict.per_claim
        ]
        diag = (
            "\n\nIt ran, but some outputs did not match the withheld reference values within tolerance:\n"
            + "\n".join(rows)
            + "\nThe reference values are withheld for blind verification. Do not guess or tune "
            "numbers — re-derive the computation from the recipe's governing model and numerical method."
        )
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v` → PASS (9 passed)
Run: `.venv/bin/pytest -q` → 97 passed

- [ ] **Step 5: 커밋**
```bash
git add src/repro/orchestrator.py tests/test_orchestrator.py
git commit -m "security: repair feedback never reveals target values or direction"
```
End with the Co-Authored-By line.

## Context (Task 3)
G1의 나머지 절반(피드백 채널). 크래시 분기(stderr tail)는 target을 포함하지 않으므로 그대로 둔다. 모델 자신의 produced 값을 보여주는 것은 누출이 아니다(자기가 만든 값).

---

## Task 4: Echo critic 모듈 (하드코딩 탐지, 순수 함수)

**Files:**
- Create: `src/repro/critic.py`
- Test: `tests/test_critic.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_critic.py`:
```python
from repro.critic import find_echoed_outputs
from repro.schemas import CodeArtifact


def _art(files):
    return CodeArtifact(files=files, entrypoint="python main.py")


def test_flags_exact_literal_echo():
    art = _art({"main.py": "v = 0.162391\nprint(v)\n"})
    assert find_echoed_outputs(art, {"qc": 0.162391}) == ["qc"]


def test_does_not_flag_computed_value():
    # 리터럴은 0.1과 0.0623뿐 — 산출값 0.1623은 계산으로만 나온다
    art = _art({"main.py": "v = 0.1 + 0.0623\n"})
    assert find_echoed_outputs(art, {"qc": 0.1623}) == []


def test_flags_negative_literal():
    art = _art({"main.py": "e = -3.5\n"})
    assert find_echoed_outputs(art, {"energy": -3.5}) == ["energy"]


def test_non_python_files_scanned_by_regex():
    art = _art({"main.py": "pass\n", "data.txt": "precomputed answer: 0.777"})
    assert find_echoed_outputs(art, {"x": 0.777}) == ["x"]


def test_unparseable_python_falls_back_to_regex():
    art = _art({"main.py": "def broken(:\n    0.991\n"})
    assert find_echoed_outputs(art, {"x": 0.991}) == ["x"]
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_critic.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.critic'`)

- [ ] **Step 3: 구현** `src/repro/critic.py`:
```python
from __future__ import annotations

import ast
import math
import re

from .schemas import CodeArtifact

# A produced value matching a source literal this closely is treated as an echo.
_REL_TOL = 1e-9
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _literals_by_regex(source: str) -> list[float]:
    out: list[float] = []
    for tok in _NUM_RE.findall(source):
        try:
            out.append(float(tok))
        except ValueError:
            pass
    return out


def _literals_in_python(source: str) -> list[float]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _literals_by_regex(source)
    out: list[float] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            out.append(float(node.value))
        # negative literals parse as UnaryOp(USub, Constant)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
            v = node.operand.value
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(-float(v))
    return out


def find_echoed_outputs(artifact: CodeArtifact, produced: dict[str, float]) -> list[str]:
    """Keys whose produced value appears (near-)exactly as a numeric literal in the
    artifact source — the signature of a hardcoded/echoed result rather than a
    computed one. Known false-positive: a computed result that coincides with a
    legitimate parameter literal to full float precision (rare for real physics)."""
    literals: list[float] = []
    for path, content in artifact.files.items():
        if path.endswith(".py"):
            literals.extend(_literals_in_python(content))
        else:
            literals.extend(_literals_by_regex(content))
    flagged: list[str] = []
    for key, value in produced.items():
        if any(value == lit or math.isclose(value, lit, rel_tol=_REL_TOL, abs_tol=0.0) for lit in literals):
            flagged.append(key)
    return flagged
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_critic.py -v` → PASS (5 passed)
Run: `.venv/bin/pytest -q` → 102 passed

- [ ] **Step 5: 커밋**
```bash
git add src/repro/critic.py tests/test_critic.py
git commit -m "feat: add echo critic detecting hardcoded output values"
```
End with the Co-Authored-By line.

## Context (Task 4)
순수 함수 — orchestrator 통합은 Task 5. Task 2의 holdout 이후 모델은 정답을 모르므로 첫 시도 하드코딩은 사실상 불가능하지만, 스윕/우연 일치/누출 잔여 경로에 대한 심층 방어다. `.py`는 AST(주석/문자열 내 숫자는 Constant가 아니므로 무시됨), 그 외 파일·파싱 불가 코드는 regex 폴백.

---

## Task 5: Orchestrator에 critic 통합 (+ 스텁을 '계산하는' 형태로)

**Files:**
- Modify: `src/repro/schemas.py` (failure_class Literal 확장)
- Modify: `src/repro/orchestrator.py`
- Modify: `tests/test_orchestrator.py` (스텁 교체 + 테스트 2개 추가)
- Modify: `tests/test_cli_reproduce.py` (스텁 교체)

- [ ] **Step 1: 스키마 확장** — `src/repro/schemas.py`의 `Attempt.failure_class`를:
```python
    failure_class: Literal["none", "runtime_error", "numeric_mismatch", "timeout", "infra_error", "suspected_hardcode"]
```

- [ ] **Step 2: 실패하는 테스트 작성** — 먼저 두 테스트 파일의 `_impl` 스텁을 "리터럴 echo"가 아닌 "계산" 형태로 교체 (echo critic이 정당한 스텁을 오탐하지 않도록):

`tests/test_orchestrator.py`의 `_impl`:
```python
def _impl(value=None, raise_it=False):
    """An ImplementerOutput JSON whose program COMPUTES {'x': value} (so the echo
    critic does not flag it) or raises."""
    if raise_it:
        body = "raise SystemExit(1)\n"
    else:
        half = value / 2
        body = (
            "import json, os\n"
            f"v = {half!r} + {half!r}\n"
            "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': v}))\n"
        )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})
```

`tests/test_cli_reproduce.py`의 `_impl`:
```python
def _impl(value):
    half = value / 2
    body = (
        "import json, os\n"
        f"v = {half!r} + {half!r}\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': v}))\n"
    )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})
```

`tests/test_orchestrator.py`의 `_impl_xy` (best-attempt 테스트 내부)도 동일 패턴:
```python
    def _impl_xy(x, y):
        body = (
            "import json, os\n"
            f"vx = {x / 2!r} + {x / 2!r}\n"
            f"vy = {y / 2!r} + {y / 2!r}\n"
            "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': vx, 'y': vy}))\n"
        )
        return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})
```

그리고 Task 3에서 조정 예고한 assert를 확정 (`test_reproduce_repairs_numeric_mismatch_then_succeeds`):
```python
    fb = res.attempts[0].repair_feedback
    assert "target=" not in fb  # 정답 표기는 어떤 형태로도 누출되지 않는다
```

그 다음, 새 테스트 2개를 `tests/test_orchestrator.py` 끝에 추가:
```python
def _echo_impl(value):
    """A gaming artifact: writes the value as a raw literal (echo)."""
    body = (
        "import json, os\n"
        f"open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({{'x': {value}}}))\n"
    )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})


def test_reproduce_rejects_echo_then_accepts_computed(tmp_path):
    llm = FakeClient([_echo_impl(1.0), _impl(value=1.0)])  # 하드코딩 → 거부, 계산 → 승인
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.iterations_used == 2
    assert res.attempts[0].failure_class == "suspected_hardcode"
    assert res.attempts[0].verdict_status == "reproduced"  # 수치는 맞았지만 신뢰 불가로 기록
    assert "hardcoded" in res.attempts[0].repair_feedback.lower() or "literal" in res.attempts[0].repair_feedback.lower()


def test_reproduce_all_echo_is_failed_not_reproduced(tmp_path):
    llm = FakeClient([_echo_impl(1.0)] * 2)
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=2))
    assert res.status == "failed"          # 실행은 됐으나 신뢰 가능한 일치가 없음
    assert res.status != "reproduced"
    assert all(a.failure_class == "suspected_hardcode" for a in res.attempts)
```

- [ ] **Step 3: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_orchestrator.py -v`
Expected: 새 테스트 2개 FAIL (현재 echo도 reproduced로 통과), 스텁 교체된 기존 테스트는 PASS

- [ ] **Step 4: 구현** — `src/repro/orchestrator.py` 수정 3곳:

4a. import 추가:
```python
from .critic import find_echoed_outputs
```

4b. 루프 내 reproduced 조기 반환을 critic 게이트로 감싼다. 기존:
```python
        if verdict.status == "reproduced":
            return ReproduceResult(
                status="reproduced",
                ...
            )
```
교체:
```python
        if verdict.status == "reproduced":
            echoed = find_echoed_outputs(artifact, result.produced)
            if not echoed:
                return ReproduceResult(
                    status="reproduced",
                    attempts=attempts,
                    final_verdict=verdict,
                    final_artifact=artifact,
                    iterations_used=len(attempts),
                    stop_reason="reproduced",
                )
            # Values matched but appear as literal constants in the source: an
            # untrusted echo, not a computation. Reject and ask for a real derivation.
            attempt.failure_class = "suspected_hardcode"
            feedback = (
                "Echo check failed: the value(s) for "
                + ", ".join(echoed)
                + " appear as literal constants in your source code. Hardcoded or guessed results "
                "are rejected even when they match. COMPUTE each quantity from the recipe's "
                "governing model and numerical method, then write the computed variable to "
                "$REPRO_RESULTS_PATH."
            )
            attempt.repair_feedback = feedback[:_FEEDBACK_LOG_CHARS]
            continue  # not eligible for best_verdict: a flagged match is untrusted
```

4c. 소진 시 상태: "실행은 됐지만 신뢰 가능한 일치가 없는" 경우를 unreproducible과 구분. 기존 마지막 분기:
```python
    return ReproduceResult(
        status="unreproducible",  # no attempt ever executed successfully
        ...
    )
```
교체:
```python
    had_ok_execution = any(a.exec_status == "ok" for a in attempts)
    return ReproduceResult(
        # ran but no trusted match -> failed; never even executed -> unreproducible
        status="failed" if had_ok_execution else "unreproducible",
        attempts=attempts,
        final_verdict=last_verdict,
        final_artifact=last_artifact,
        iterations_used=len(attempts),
        stop_reason=stop_reason,
    )
```

- [ ] **Step 5: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_orchestrator.py tests/test_cli_reproduce.py -v` → PASS (11 + 4)
Run: `.venv/bin/pytest -q` → 104 passed (Task 4 완료 시점 102 + 2)
Run: `.venv/bin/repro --help` → 회귀 없음 확인

(주의: `test_reproduce_handles_invalid_implementer_output_without_crashing`은 exec_status가 "implement_error"라 `had_ok_execution`이 False → 여전히 unreproducible. `test_reproduce_all_runtime_errors_is_unreproducible`도 exec ok가 없어 동일. 둘 다 변경 없이 통과해야 한다.)

- [ ] **Step 6: 커밋**
```bash
git add src/repro/schemas.py src/repro/orchestrator.py tests/test_orchestrator.py tests/test_cli_reproduce.py
git commit -m "feat: orchestrator rejects echoed results via critic before declaring reproduced"
```
End with the Co-Authored-By line.

## Context (Task 5)
reproduced 승격 직전이 유일한 게이트 지점이다(실패한 시도는 검사 의미 없음). 플래그된 시도는 attempt log에 `verdict_status="reproduced"`+`failure_class="suspected_hardcode"`로 투명하게 남기되, best_verdict 자격과 조기 반환에서 제외한다 — 그렇지 않으면 소진 경로가 플래그된 verdict를 "best"로 반환해 게이밍이 우회된다. 테스트 스텁이 리터럴 echo였던 것은 의도된 가짜였으므로, critic 도입과 함께 "계산하는 스텁"으로 바꾼다(critic이 올바르게 동작한다는 부수 증명이기도 하다).

---

## Done Criteria (Plan 4)
- `.venv/bin/pytest` 전체 통과 (92 → 104).
- Implementer prompt와 수리 피드백 어디에도 target 값·tolerance·방향이 나타나지 않는다 (테스트로 고정).
- 생성 코드는 부모 env의 비밀을 볼 수 없다 (화이트리스트, 테스트로 고정).
- 산출값이 소스 리터럴과 일치하면 reproduced로 승격되지 않고 `suspected_hardcode`로 기록 후 수리 루프가 계속된다.
- 모든 게이트는 결정론적(LLM 무관)이며 attempt log에 투명하게 남는다.

## 라이브 재검증 (수동, 구현 완료 후)
블라인딩 후에도 정직한 경로가 성공하는지 시드 논문으로 확인한다:
```bash
.venv/bin/repro reproduce --recipe runs/seed1/recipe.json --run-id seed1_blind --max-iterations 5 --timeout 120
```
기대: 모델이 q_c 값을 모른 채 생성함수 코드를 짜서 `reproduced`. 이전 실행(0.1623 계산)은 정답을 보고도 진짜 계산을 했으므로, 블라인드에서도 성공할 가능성이 높다. 실패하면 attempt log가 "정답 없이 어디까지 가는가"의 정직한 측정이 된다 — 그 자체로 가치 있는 데이터.

## 다음 단계 (이 플랜 범위 밖)
- 네트워크 격리(생성 코드의 아웃바운드 차단) — Docker executor와 함께.
- 파라미터 주입 계약 기반의 진짜 섭동 critic (코드가 params.json을 읽도록 강제 → 입력을 흔들어 출력 민감도 검사).
- 곡선/분포 타깃(`TargetClaim`의 배열 확장) — 단일 스칼라 한계 해소.
- 클래스 A 신호: 반복 numeric_mismatch 패턴을 attempt log에 "recipe 의심" 힌트로 집계.
