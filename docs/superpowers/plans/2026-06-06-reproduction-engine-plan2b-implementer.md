# Reproduction Engine — Plan 2b: Implementer 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `ReproductionRecipe`를 받아 논문의 핵심 수치를 from-scratch로 계산하는 실행 가능한 `CodeArtifact`(math→code)를 LLM으로 생성하되, 출력 계약 불변식(`output_keys == target_claims.key`)을 서버에서 강제하는 Implementer 모듈과 `repro implement` CLI를 구축한다.

**Architecture:** 기존 `LLMClient`/`complete_model` 패턴을 재사용한다. LLM은 코드 파일·진입점·의존성만 생성하고(`ImplementerOutput`), `output_keys`는 LLM을 신뢰하지 않고 코드가 recipe의 `target_claims.key`로 강제 설정한다. 생성 코드는 Plan 1의 출력 계약(`$REPRO_RESULTS_PATH`에 명명된 수치 JSON 기록)을 따르도록 프롬프트로 지시한다. 산출된 `CodeArtifact`는 Plan 1의 `repro verify`(executor+verifier)가 그대로 소비한다 — 이 호환성을 결정론적 통합 테스트로 증명한다.

**Tech Stack:** Python 3.11+, pydantic v2, openai, pytest. 기존 repro 패키지 위에 얹는다(Plan 1 executor/verifier/schemas, Plan 2 llm/config 재사용).

상세 설계 근거: [스펙 문서](../specs/2026-06-05-stem-paper-reproduction-agent-design.md) · 선행: [Plan 1](2026-06-05-reproduction-engine-plan1-deterministic-core.md), [Plan 2](2026-06-06-reproduction-engine-plan2-llm-ingest-recipe.md)

---

## File Structure

```
AIScientist/
  src/repro/
    implementer.py     # NEW: ImplementerOutput + implement_recipe(recipe, llm) -> CodeArtifact
    cli.py             # MODIFY: add `implement` subcommand
  tests/
    test_implementer.py    # NEW (FakeClient unit tests + executor/verifier integration)
    test_cli_implement.py   # NEW (FakeClient-injected CLI tests)
```

설계 원칙: LLM은 "코드 내용"만 생성하고, "검증 키 집합"은 결정론적으로 강제한다. Implementer의 출력이 Plan 1 검증 파이프라인과 맞물리는지를 실제 LLM 없이 결정론적으로 검증한다.

---

## Task 1: Implementer 모듈 (recipe → CodeArtifact, output_keys 강제)

**Files:**
- Create: `src/repro/implementer.py`
- Test: `tests/test_implementer.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_implementer.py`:
```python
import json
import sys

from repro.executor import LocalSubprocessExecutor
from repro.implementer import ImplementerOutput, implement_recipe
from repro.llm import FakeClient
from repro.schemas import CodeArtifact, ReproductionRecipe, TargetClaim, Tolerance
from repro.verifier import verify


def _recipe(keys_values):
    claims = [
        TargetClaim(key=k, value=v, tolerance=Tolerance(type="rel", value=0.05))
        for k, v in keys_values
    ]
    return ReproductionRecipe(governing_model="m", numerical_method="n", target_claims=claims)


def test_implementer_output_schema_defaults():
    out = ImplementerOutput(files={"main.py": "pass"}, entrypoint="python main.py")
    assert out.deps == []
    assert out.gpu is False


def test_implement_enforces_output_keys_from_claims():
    recipe = _recipe([("a", 1.0), ("b", 2.0)])
    # the model omits output_keys entirely; implement_recipe must set them from the claims
    model_json = json.dumps({"files": {"main.py": "pass"}, "entrypoint": "python main.py", "deps": ["numpy"], "gpu": False})
    art = implement_recipe(recipe, FakeClient([model_json]))
    assert isinstance(art, CodeArtifact)
    assert art.output_keys == ["a", "b"]  # exactly the claim keys, in order
    assert art.entrypoint == "python main.py"
    assert art.env_spec.deps == ["numpy"]


def test_implement_prompt_names_keys_and_output_contract():
    recipe = _recipe([("energy", 42.0)])
    fake = FakeClient([json.dumps({"files": {"main.py": "x"}, "entrypoint": "python main.py"})])
    implement_recipe(recipe, fake)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "energy" in blob                 # the required claim key is named
    assert "REPRO_RESULTS_PATH" in blob     # the output contract is communicated


def test_implemented_artifact_runs_and_verifies(tmp_path):
    recipe = _recipe([("threshold", 0.5)])
    program = (
        "import json, os\n"
        "with open(os.environ['REPRO_RESULTS_PATH'], 'w') as f:\n"
        "    json.dump({'threshold': 0.5}, f)\n"
    )
    model_json = json.dumps({
        "files": {"main.py": program},
        "entrypoint": f"{sys.executable} main.py",
        "deps": [],
        "gpu": False,
    })
    art = implement_recipe(recipe, FakeClient([model_json]))
    result = LocalSubprocessExecutor().run(art, tmp_path)
    verdict = verify(result, recipe.target_claims)
    assert verdict.status == "reproduced"  # Implementer output flows through Plan 1 verify
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_implementer.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.implementer'`)

- [ ] **Step 3: 구현** `src/repro/implementer.py`:
```python
from __future__ import annotations

from pydantic import BaseModel, Field

from .llm import LLMClient, complete_model
from .schemas import CodeArtifact, EnvSpec, ReproductionRecipe

IMPLEMENT_SYSTEM = (
    "You write a self-contained Python program that reproduces a paper's key "
    "numerical results from a ReproductionRecipe, implementing the governing model "
    "and numerical method from scratch. Reply with a single JSON object and nothing else."
)

IMPLEMENT_INSTRUCTIONS = (
    "Produce a JSON object with keys: files (object mapping relative file path -> "
    "file content; must include the entrypoint's file), entrypoint (a shell command "
    "that runs the program, e.g. 'python main.py'), deps (array of pip package names "
    "the code imports beyond the standard library), gpu (boolean; true only if the "
    "code requires a GPU). The program MUST compute each required result and write a "
    "single JSON object to the file path given by the environment variable "
    "REPRO_RESULTS_PATH, using EXACTLY these keys, one numeric value each: __KEYS__. "
    "Write the results to that file (do not only print them). Output JSON only.\n\n"
    "RECIPE JSON:\n"
)


class ImplementerOutput(BaseModel):
    """What the LLM is asked to produce. output_keys are NOT taken from here —
    they are enforced by implement_recipe from the recipe's target_claims."""

    files: dict[str, str]
    entrypoint: str
    deps: list[str] = Field(default_factory=list)
    gpu: bool = False


def implement_recipe(recipe: ReproductionRecipe, llm: LLMClient) -> CodeArtifact:
    output_keys = [c.key for c in recipe.target_claims]
    keys_text = ", ".join(output_keys) or "(no target claims)"
    instructions = IMPLEMENT_INSTRUCTIONS.replace("__KEYS__", keys_text)
    user_parts = [{"type": "text", "text": instructions + recipe.model_dump_json(indent=2)}]

    out = complete_model(llm, IMPLEMENT_SYSTEM, user_parts, ImplementerOutput)
    return CodeArtifact(
        files=out.files,
        entrypoint=out.entrypoint,
        env_spec=EnvSpec(deps=out.deps, gpu=out.gpu),
        output_keys=output_keys,  # invariant: enforced from claims, never trusted to the LLM
    )
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_implementer.py -v` → PASS (4 passed)
Run: `.venv/bin/pytest -q` → 전체 PASS (Plan 1+2의 66 + 4 = 70 passed)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/implementer.py tests/test_implementer.py
git commit -m "feat: add implementer turning a recipe into a verifiable CodeArtifact"
```
End the commit message with:
```
Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
```

## Context (Task 1)
`implement_recipe` is the math→code step. The LLM fills `ImplementerOutput` (files/entrypoint/deps/gpu); `output_keys` is set from `recipe.target_claims` so the spec invariant `output_keys == {c.key for c in target_claims}` holds by construction — the CLI guard from Plan 1 can never trip on Implementer output. The prompt names the exact claim keys and the `$REPRO_RESULTS_PATH` output contract. The integration test proves the produced `CodeArtifact` runs through Plan 1's `LocalSubprocessExecutor` + `verify` to a `reproduced` verdict, with NO real LLM (the FakeClient returns a real small program).

---

## Task 2: CLI `implement` 커맨드

**Files:**
- Modify: `src/repro/cli.py`
- Test: `tests/test_cli_implement.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_cli_implement.py`:
```python
import json

from repro.cli import main
from repro.llm import FakeClient
from repro.schemas import CodeArtifact


def _recipe_json():
    return json.dumps({
        "governing_model": "m",
        "numerical_method": "n",
        "parameters": [],
        "inputs": [],
        "target_claims": [
            {"key": "threshold", "value": 0.5, "tolerance": {"type": "rel", "value": 0.05}}
        ],
        "assumptions": [],
        "confidence": {},
    })


def _impl_json():
    return json.dumps({
        "files": {"main.py": "import json, os\nopen(os.environ['REPRO_RESULTS_PATH'],'w').write('{\"threshold\": 0.5}')\n"},
        "entrypoint": "python main.py",
        "deps": [],
        "gpu": False,
    })


def test_implement_writes_artifact(tmp_path):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json())
    out = tmp_path / "artifact.json"
    rc = main(["implement", "--recipe", str(recipe), "--out", str(out)],
              llm=FakeClient([_impl_json()]))
    assert rc == 0
    art = CodeArtifact.model_validate_json(out.read_text())
    assert art.output_keys == ["threshold"]  # enforced from the recipe's claims
    assert "main.py" in art.files


def test_implement_missing_recipe_returns_exit_2(tmp_path, capsys):
    rc = main(["implement", "--recipe", str(tmp_path / "nope.json"), "--out", str(tmp_path / "a.json")],
              llm=FakeClient([_impl_json()]))
    assert rc == 2
    assert "not found" in capsys.readouterr().err


def test_implement_invalid_model_output_returns_exit_2(tmp_path, capsys):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json())
    out = tmp_path / "artifact.json"
    # ImplementerOutput requires files + entrypoint; "{}" fails twice (initial + retry)
    rc = main(["implement", "--recipe", str(recipe), "--out", str(out)],
              llm=FakeClient(["{}", "{}"]))
    assert rc == 2
    assert "valid CodeArtifact" in capsys.readouterr().err
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_cli_implement.py -v`
Expected: FAIL (`argument cmd: invalid choice: 'implement'`)

- [ ] **Step 3: `src/repro/cli.py` 수정 (3개 편집).** 먼저 파일을 읽어 현재 상태를 확인하라.

3a. import에 implementer와 ReproductionRecipe를 추가. 기존:
```python
from .implementer import ... (없음)
from .schemas import CodeArtifact, PaperDoc, TargetClaim
```
다음으로 바꾼다(implementer import 추가, schemas에 ReproductionRecipe 추가):
```python
from .implementer import implement_recipe
from .schemas import CodeArtifact, PaperDoc, ReproductionRecipe, TargetClaim
```
(import 순서는 알파벳/기존 스타일을 따른다. `from .implementer import implement_recipe` 줄은 `from .executor import ...` 와 `from .ingestor import ...` 사이 또는 인접한 기존 로컬 import 블록 안에 둔다.)

3b. `cmd_extract_recipe` 정의 바로 아래(또는 `cmd_verify` 위 어디든, 다른 cmd_* 핸들러들과 같은 영역)에 새 핸들러를 추가:
```python
def cmd_implement(args: argparse.Namespace, llm=None) -> int:
    llm = llm or _build_llm()
    try:
        recipe = ReproductionRecipe.model_validate_json(Path(args.recipe).read_text())
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: invalid recipe: {exc}", file=sys.stderr)
        return 2
    try:
        artifact = implement_recipe(recipe, llm)
    except ValidationError as exc:
        print(f"error: model did not return a valid CodeArtifact: {exc}", file=sys.stderr)
        return 2
    _write_output(args.out, artifact.model_dump_json(indent=2))
    print(f"CodeArtifact written to {args.out}")
    print("Next: run `repro verify --artifact <out> --recipe <recipe>` to score it.")
    return 0
```

3c. `main()`의 서브파서 등록부에서 `extract-recipe` 서브파서 등록 블록 바로 아래에 `implement` 서브파서를 추가:
```python
    im = sub.add_parser("implement", help="generate a runnable CodeArtifact from a ReproductionRecipe")
    im.add_argument("--recipe", required=True, help="path to the ReproductionRecipe JSON")
    im.add_argument("--out", required=True, help="path to write the CodeArtifact JSON")
    im.set_defaults(func=cmd_implement)
```
(기존 `args = parser.parse_args(argv)` / `return args.func(args, llm)` 줄은 그대로 둔다.)

- [ ] **Step 4: 테스트 통과 확인 + 전체 스위트 + CLI**

Run: `.venv/bin/pytest tests/test_cli_implement.py -v` → PASS (3 passed)
Run: `.venv/bin/pytest -q` → 전체 PASS (70 + 3 = 73 passed)
Run: `.venv/bin/repro --help` → verify / ingest / extract-recipe / implement 네 서브커맨드 표시

- [ ] **Step 5: 커밋**
```bash
git add src/repro/cli.py tests/test_cli_implement.py
git commit -m "feat: add implement CLI command (recipe -> CodeArtifact)"
```
End the commit message with:
```
Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
```

## Context (Task 2)
`cmd_implement` follows the same shape as `cmd_ingest`/`cmd_extract_recipe`: lazy `_build_llm()` (so injected `FakeClient` keeps CI key-free), exit-2 on missing/invalid recipe and on invalid model output, `_write_output` to create the `--out` parent dir. It loads a full `ReproductionRecipe` JSON (as written by `repro extract-recipe`) and writes a `CodeArtifact` JSON (as consumed by `repro verify`), completing the PDF → ingest → extract-recipe → implement → verify chain (the repair loop that retries on a failed verdict is Plan 3).

---

## Done Criteria (Plan 2b)
- `.venv/bin/pytest`가 전부 통과한다 (Plan 1+2의 66 + Plan 2b의 7 = 73).
- `implement_recipe`가 `output_keys`를 recipe의 `target_claims.key`로 강제하여 Plan 1 불변식이 구성상 항상 성립한다.
- 생성된 `CodeArtifact`가 Plan 1의 `LocalSubprocessExecutor` + `verify`를 통과해 `reproduced`가 나오는 것을 결정론적으로(실 LLM 없이) 검증한다.
- `repro implement --recipe recipe.json --out artifact.json` 가 동작하고, 산출물은 `repro verify`가 그대로 소비한다.

## 다음 단계 (이 플랜 범위 밖)
- **Plan 3 — Orchestrator & E2E**: 실패 종류별 라우팅(추출/구현/수치불일치/인프라), 예산(반복·시간·비용), attempt log, 그리고 PDF → ingest → extract → implement → verify → (불일치 시 수리) 의 닫힌 루프. 시드 논문 `arXiv:cond-mat/0007300` end-to-end `reproduced` 완주.
- 시드 논문 골든 recipe/artifact 픽스처(라이브 평가 후 손라벨) → 회귀 테스트로 승격.
