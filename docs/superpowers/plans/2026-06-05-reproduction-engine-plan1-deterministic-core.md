# Reproduction Engine — Plan 1: Deterministic Core 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 손으로 작성한 `CodeArtifact`를 격리 실행하고 핵심 수치를 허용오차로 채점하는, LLM 비의존의 결정론적 실행+검증 코어와 `repro verify` CLI를 구축한다.

**Architecture:** 6모듈 파이프라인 중 결정론적 하위 절반(스키마 · Executor · Verifier · RunStore · CLI)을 먼저 만든다. 모든 모듈은 pydantic 스키마로만 통신하고 산출물은 JSON으로 디스크에 직렬화한다. Executor는 인터페이스 뒤에 `LocalSubprocessExecutor`를 두어 향후 Docker/GPU 실행기를 끼울 수 있게 한다.

**Tech Stack:** Python 3.11+, pydantic v2, pytest, argparse, 표준 라이브러리 subprocess.

상세 설계 근거: [스펙 문서](../specs/2026-06-05-stem-paper-reproduction-agent-design.md)

---

## File Structure

```
AIScientist/
  pyproject.toml                 # 패키지/테스트 설정
  src/repro/__init__.py
  src/repro/schemas.py           # 모든 pydantic 모델 (모듈 간 데이터 계약)
  src/repro/verifier.py          # verify(ExecutionResult, claims) -> Verdict  (결정론적, 최우선)
  src/repro/executor.py          # Executor 프로토콜 + LocalSubprocessExecutor (출력 계약/타임아웃)
  src/repro/runstore.py          # 산출물 직렬화/로드 + 런 디렉토리 레이아웃
  src/repro/cli.py               # `repro verify` 진입점
  tests/test_schemas.py
  tests/test_verifier.py
  tests/test_executor.py
  tests/test_runstore.py
  tests/test_cli.py
```

각 파일은 단일 책임을 가진다. `schemas.py`는 데이터 계약만, `verifier.py`는 채점 로직만, `executor.py`는 실행만, `runstore.py`는 영속화만, `cli.py`는 배선만 담당한다.

---

## Task 1: 프로젝트 셋업

**Files:**
- Create: `pyproject.toml`
- Create: `src/repro/__init__.py`
- Create: `tests/test_smoke.py`

- [ ] **Step 1: git 저장소 초기화 (아직 git repo 아님)**

Run:
```bash
cd /Users/chanuklim/Project/AIScientist && git init && printf "runs/\n__pycache__/\n*.pyc\n.venv/\n.pytest_cache/\n*.egg-info/\n" > .gitignore
```
Expected: `Initialized empty Git repository ...`

- [ ] **Step 2: `pyproject.toml` 작성**

```toml
[project]
name = "repro"
version = "0.1.0"
description = "Paper reproduction engine - deterministic core"
requires-python = ">=3.11"
dependencies = ["pydantic>=2.6"]

[project.optional-dependencies]
dev = ["pytest>=8.0"]

[project.scripts]
repro = "repro.cli:main"

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
```

- [ ] **Step 3: 패키지 초기화 파일 작성**

`src/repro/__init__.py`:
```python
"""Paper reproduction engine - deterministic core."""

__version__ = "0.1.0"
```

- [ ] **Step 4: 스모크 테스트 작성**

`tests/test_smoke.py`:
```python
def test_import_package():
    import repro

    assert repro.__version__ == "0.1.0"
```

- [ ] **Step 5: 가상환경 구성 + 의존성 설치**

Run:
```bash
cd /Users/chanuklim/Project/AIScientist && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
```
Expected: `Successfully installed ... pydantic ... pytest ...`

- [ ] **Step 6: 스모크 테스트 실행**

Run: `.venv/bin/pytest tests/test_smoke.py -v`
Expected: PASS (`test_import_package PASSED`)

- [ ] **Step 7: 커밋**

```bash
git add pyproject.toml .gitignore src/repro/__init__.py tests/test_smoke.py
git commit -m "chore: scaffold repro package with pytest"
```

---

## Task 2: 데이터 계약 스키마

**Files:**
- Create: `src/repro/schemas.py`
- Test: `tests/test_schemas.py`

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/test_schemas.py`:
```python
import json

from repro.schemas import (
    CodeArtifact,
    ExecutionResult,
    TargetClaim,
    Tolerance,
    Verdict,
    ClaimVerdict,
)


def test_target_claim_roundtrip():
    claim = TargetClaim(
        key="critical_threshold",
        value=0.5,
        units="",
        tolerance=Tolerance(type="rel", value=0.05),
        source="Fig 2",
    )
    dumped = claim.model_dump_json()
    loaded = TargetClaim.model_validate_json(dumped)
    assert loaded == claim


def test_code_artifact_defaults():
    art = CodeArtifact(files={"main.py": "print('hi')"}, entrypoint="python main.py")
    assert art.env_spec.gpu is False
    assert art.output_keys == []


def test_execution_result_defaults():
    res = ExecutionResult(status="ok")
    assert res.produced == {}
    assert res.logs.stdout == ""


def test_verdict_serializes_nested_claims():
    v = Verdict(
        per_claim=[ClaimVerdict(key="k", target=1.0, produced=1.0, passed=True, error_margin=0.0)],
        score=1.0,
        status="reproduced",
        report="1/1",
    )
    assert json.loads(v.model_dump_json())["per_claim"][0]["passed"] is True
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_schemas.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.schemas'`)

- [ ] **Step 3: 스키마 구현**

`src/repro/schemas.py`:
```python
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Tolerance(BaseModel):
    type: Literal["rel", "abs"]
    value: float


class TargetClaim(BaseModel):
    key: str
    value: float
    units: str = ""
    tolerance: Tolerance
    source: str = ""


class EnvSpec(BaseModel):
    python: str = "3.11"
    deps: list[str] = Field(default_factory=list)
    gpu: bool = False


class CodeArtifact(BaseModel):
    files: dict[str, str]
    entrypoint: str
    env_spec: EnvSpec = Field(default_factory=EnvSpec)
    output_keys: list[str] = Field(default_factory=list)


class Logs(BaseModel):
    stdout: str = ""
    stderr: str = ""


class ExecutionResult(BaseModel):
    status: Literal["ok", "runtime_error", "timeout", "infra_error"]
    produced: dict[str, float] = Field(default_factory=dict)
    logs: Logs = Field(default_factory=Logs)
    artifacts: list[str] = Field(default_factory=list)
    resource_use: dict[str, float] = Field(default_factory=dict)


class ClaimVerdict(BaseModel):
    key: str
    target: float
    produced: Optional[float]
    passed: bool
    error_margin: Optional[float]


class Verdict(BaseModel):
    per_claim: list[ClaimVerdict]
    score: float
    status: Literal["reproduced", "partial", "failed", "unreproducible"]
    report: str = ""
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_schemas.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: 커밋**

```bash
git add src/repro/schemas.py tests/test_schemas.py
git commit -m "feat: add pydantic data-contract schemas"
```

---

## Task 3: Verifier (결정론적 채점, 최우선)

**Files:**
- Create: `src/repro/verifier.py`
- Test: `tests/test_verifier.py`

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/test_verifier.py`:
```python
from repro.schemas import ExecutionResult, TargetClaim, Tolerance
from repro.verifier import verify


def _claim(key, value, ttype, tol):
    return TargetClaim(key=key, value=value, tolerance=Tolerance(type=ttype, value=tol))


def test_all_pass_relative_within_tolerance():
    claims = [_claim("a", 100.0, "rel", 0.05)]
    res = ExecutionResult(status="ok", produced={"a": 103.0})  # 3% off
    v = verify(res, claims)
    assert v.status == "reproduced"
    assert v.score == 1.0
    assert v.per_claim[0].passed is True


def test_relative_outside_tolerance_fails():
    claims = [_claim("a", 100.0, "rel", 0.05)]
    res = ExecutionResult(status="ok", produced={"a": 110.0})  # 10% off
    v = verify(res, claims)
    assert v.status == "failed"
    assert v.per_claim[0].passed is False
    assert abs(v.per_claim[0].error_margin - 0.10) < 1e-9


def test_absolute_tolerance_boundary_inclusive():
    claims = [_claim("a", 1.0, "abs", 0.1)]
    res = ExecutionResult(status="ok", produced={"a": 1.1})  # exactly on boundary
    v = verify(res, claims)
    assert v.per_claim[0].passed is True


def test_partial_when_some_pass():
    claims = [
        _claim("a", 1.0, "abs", 0.1),
        _claim("b", 2.0, "abs", 0.1),
    ]
    res = ExecutionResult(status="ok", produced={"a": 1.05, "b": 5.0})
    v = verify(res, claims)
    assert v.status == "partial"
    assert v.score == 0.5


def test_missing_key_is_failed_with_none_margin():
    claims = [_claim("a", 1.0, "abs", 0.1)]
    res = ExecutionResult(status="ok", produced={})
    v = verify(res, claims)
    assert v.per_claim[0].produced is None
    assert v.per_claim[0].error_margin is None
    assert v.per_claim[0].passed is False
    assert v.status == "failed"


def test_zero_target_relative_falls_back_to_absolute():
    # relative tolerance is undefined at target 0, so margin is computed absolutely.
    # produced 0.1 with abs margin 0.1 > tolerance 0.05 -> fails (proves no div-by-zero, abs fallback).
    claims = [_claim("a", 0.0, "rel", 0.05)]
    res = ExecutionResult(status="ok", produced={"a": 0.1})
    v = verify(res, claims)
    assert abs(v.per_claim[0].error_margin - 0.1) < 1e-9
    assert v.per_claim[0].passed is False


def test_nonzero_exec_status_is_failed():
    claims = [_claim("a", 1.0, "abs", 0.1)]
    res = ExecutionResult(status="runtime_error")
    v = verify(res, claims)
    assert v.status == "failed"
    assert v.per_claim[0].produced is None
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_verifier.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.verifier'`)

- [ ] **Step 3: Verifier 구현**

`src/repro/verifier.py`:
```python
from __future__ import annotations

from .schemas import ClaimVerdict, ExecutionResult, TargetClaim, Verdict


def _margin(target: float, produced: float, ttype: str) -> float:
    if ttype == "abs":
        return abs(produced - target)
    denom = abs(target)
    if denom == 0.0:  # relative tolerance undefined at zero -> fall back to absolute
        return abs(produced - target)
    return abs(produced - target) / denom


def verify(execution: ExecutionResult, claims: list[TargetClaim]) -> Verdict:
    executed = execution.status == "ok"
    per_claim: list[ClaimVerdict] = []
    for c in claims:
        produced = execution.produced.get(c.key) if executed else None
        if produced is None:
            per_claim.append(
                ClaimVerdict(key=c.key, target=c.value, produced=None, passed=False, error_margin=None)
            )
            continue
        margin = _margin(c.value, produced, c.tolerance.type)
        per_claim.append(
            ClaimVerdict(
                key=c.key,
                target=c.value,
                produced=produced,
                passed=margin <= c.tolerance.value,
                error_margin=margin,
            )
        )

    total = len(claims)
    passed = sum(1 for p in per_claim if p.passed)
    score = passed / total if total else 0.0
    if executed and total > 0 and passed == total:
        status = "reproduced"
    elif passed > 0:
        status = "partial"
    else:
        status = "failed"
    report = f"{passed}/{total} claims reproduced (score={score:.2f}), exec={execution.status}"
    return Verdict(per_claim=per_claim, score=score, status=status, report=report)
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_verifier.py -v`
Expected: PASS (7 passed)

- [ ] **Step 5: 커밋**

```bash
git add src/repro/verifier.py tests/test_verifier.py
git commit -m "feat: add tolerance-based verifier with failure-class status"
```

---

## Task 4: LocalSubprocessExecutor (출력 계약 + 격리 실행)

**Files:**
- Create: `src/repro/executor.py`
- Test: `tests/test_executor.py`

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/test_executor.py`:
```python
from repro.executor import LocalSubprocessExecutor
from repro.schemas import CodeArtifact


def _artifact(body: str, output_keys, entrypoint="python main.py"):
    return CodeArtifact(files={"main.py": body}, entrypoint=entrypoint, output_keys=output_keys)


def test_ok_writes_results_via_contract(tmp_path):
    body = (
        "import json, os\n"
        "with open(os.environ['REPRO_RESULTS_PATH'], 'w') as f:\n"
        "    json.dump({'energy': 42.0, 'ignored': 'x'}, f)\n"
    )
    art = _artifact(body, output_keys=["energy"])
    res = LocalSubprocessExecutor().run(art, tmp_path)
    assert res.status == "ok"
    assert res.produced == {"energy": 42.0}  # only declared output_keys, coerced to float


def test_runtime_error_on_nonzero_exit(tmp_path):
    art = _artifact("raise SystemExit(3)\n", output_keys=["energy"])
    res = LocalSubprocessExecutor().run(art, tmp_path)
    assert res.status == "runtime_error"


def test_runtime_error_when_results_missing(tmp_path):
    art = _artifact("print('did nothing')\n", output_keys=["energy"])
    res = LocalSubprocessExecutor().run(art, tmp_path)
    assert res.status == "runtime_error"
    assert "results.json not produced" in res.logs.stderr


def test_timeout(tmp_path):
    art = _artifact("import time; time.sleep(5)\n", output_keys=["energy"])
    res = LocalSubprocessExecutor(timeout_s=0.5).run(art, tmp_path)
    assert res.status == "timeout"


def test_results_written_to_run_dir(tmp_path):
    body = (
        "import json, os\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'energy': 1.0}))\n"
    )
    art = _artifact(body, output_keys=["energy"])
    LocalSubprocessExecutor().run(art, tmp_path)
    assert (tmp_path / "results.json").exists()
    assert (tmp_path / "main.py").exists()
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_executor.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.executor'`)

- [ ] **Step 3: Executor 구현**

`src/repro/executor.py`:
```python
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Protocol

from .schemas import CodeArtifact, ExecutionResult, Logs


class Executor(Protocol):
    def run(self, artifact: CodeArtifact, run_dir: Path) -> ExecutionResult:
        ...


class LocalSubprocessExecutor:
    """Runs the artifact entrypoint in a subprocess. The artifact must write its
    declared output_keys to the JSON file at $REPRO_RESULTS_PATH (output contract).

    NOTE: This is the MVP executor. It assumes dependencies are already available
    in the current environment. A Docker/GPU executor implementing the same
    Executor protocol is a later task (see spec section 6)."""

    def __init__(self, timeout_s: float = 60.0):
        self.timeout_s = timeout_s

    def run(self, artifact: CodeArtifact, run_dir: Path) -> ExecutionResult:
        run_dir = Path(run_dir)
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            for rel, content in artifact.files.items():
                fp = run_dir / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(content)
            results_path = run_dir / "results.json"
            env = dict(os.environ)
            env["REPRO_RESULTS_PATH"] = str(results_path)
        except Exception as exc:  # filesystem/setup failure -> infra
            return ExecutionResult(status="infra_error", logs=Logs(stderr=str(exc)))

        start = time.monotonic()
        try:
            proc = subprocess.run(
                artifact.entrypoint,
                shell=True,
                cwd=str(run_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            return ExecutionResult(
                status="timeout",
                logs=Logs(stdout=exc.stdout or "", stderr=exc.stderr or ""),
                resource_use={"wall_time": time.monotonic() - start},
            )

        wall = time.monotonic() - start
        logs = Logs(stdout=proc.stdout, stderr=proc.stderr)

        if proc.returncode != 0:
            return ExecutionResult(status="runtime_error", logs=logs, resource_use={"wall_time": wall})

        if not results_path.exists():
            return ExecutionResult(
                status="runtime_error",
                logs=Logs(stdout=proc.stdout, stderr=proc.stderr + "\n[executor] results.json not produced"),
                resource_use={"wall_time": wall},
            )
        try:
            raw = json.loads(results_path.read_text())
        except Exception as exc:
            return ExecutionResult(
                status="runtime_error",
                logs=Logs(stdout=proc.stdout, stderr=proc.stderr + f"\n[executor] results.json parse error: {exc}"),
                resource_use={"wall_time": wall},
            )

        produced: dict[str, float] = {}
        for key in artifact.output_keys:
            if key in raw:
                try:
                    produced[key] = float(raw[key])
                except (TypeError, ValueError):
                    pass  # non-numeric declared output is dropped; Verifier treats as missing
        return ExecutionResult(status="ok", produced=produced, logs=logs, resource_use={"wall_time": wall})
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_executor.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: 커밋**

```bash
git add src/repro/executor.py tests/test_executor.py
git commit -m "feat: add local subprocess executor with output contract"
```

---

## Task 5: RunStore (산출물 영속화)

**Files:**
- Create: `src/repro/runstore.py`
- Test: `tests/test_runstore.py`

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/test_runstore.py`:
```python
from repro.runstore import RunStore
from repro.schemas import Verdict, ClaimVerdict


def test_save_then_load_roundtrip(tmp_path):
    store = RunStore(tmp_path)
    verdict = Verdict(
        per_claim=[ClaimVerdict(key="k", target=1.0, produced=1.0, passed=True, error_margin=0.0)],
        score=1.0,
        status="reproduced",
        report="1/1",
    )
    store.save("run42", "verdict", verdict)
    loaded = store.load("run42", "verdict", Verdict)
    assert loaded == verdict
    assert (tmp_path / "run42" / "verdict.json").exists()


def test_run_dir_is_created(tmp_path):
    store = RunStore(tmp_path)
    d = store.run_dir("abc")
    assert d.exists()
    assert d.name == "abc"
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_runstore.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.runstore'`)

- [ ] **Step 3: RunStore 구현**

`src/repro/runstore.py`:
```python
from __future__ import annotations

from pathlib import Path
from typing import Type, TypeVar

from pydantic import BaseModel

M = TypeVar("M", bound=BaseModel)


class RunStore:
    """Run directory layout: <base>/<run_id>/<name>.json per serialized artifact."""

    def __init__(self, base: Path):
        self.base = Path(base)

    def run_dir(self, run_id: str) -> Path:
        d = self.base / run_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save(self, run_id: str, name: str, obj: BaseModel) -> Path:
        path = self.run_dir(run_id) / f"{name}.json"
        path.write_text(obj.model_dump_json(indent=2))
        return path

    def load(self, run_id: str, name: str, model_cls: Type[M]) -> M:
        path = self.run_dir(run_id) / f"{name}.json"
        return model_cls.model_validate_json(path.read_text())
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_runstore.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: 커밋**

```bash
git add src/repro/runstore.py tests/test_runstore.py
git commit -m "feat: add run store for serialized artifacts"
```

---

## Task 6: CLI `repro verify` (배선 + 통합 테스트)

**Files:**
- Create: `src/repro/cli.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: 실패하는 통합 테스트 작성**

`tests/test_cli.py`:
```python
import json

from repro.cli import main


def _write_artifact(path):
    body = (
        "import json, os\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'threshold': 0.51}))\n"
    )
    artifact = {
        "files": {"main.py": body},
        "entrypoint": "python main.py",
        "env_spec": {"python": "3.11", "deps": [], "gpu": False},
        "output_keys": ["threshold"],
    }
    path.write_text(json.dumps(artifact))


def _write_recipe(path):
    recipe = {
        "target_claims": [
            {"key": "threshold", "value": 0.5, "units": "", "tolerance": {"type": "rel", "value": 0.05}, "source": "Fig 2"}
        ]
    }
    path.write_text(json.dumps(recipe))


def test_verify_reproduced_returns_zero(tmp_path, capsys):
    art = tmp_path / "artifact.json"
    rec = tmp_path / "recipe.json"
    _write_artifact(art)
    _write_recipe(rec)
    rc = main([
        "verify", "--artifact", str(art), "--recipe", str(rec),
        "--run-id", "r1", "--runs-dir", str(tmp_path / "runs"),
    ])
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "reproduced"
    assert rc == 0
    assert (tmp_path / "runs" / "r1" / "verdict.json").exists()
    assert (tmp_path / "runs" / "r1" / "execution_result.json").exists()


def test_verify_failed_returns_nonzero(tmp_path, capsys):
    art = tmp_path / "artifact.json"
    rec = tmp_path / "recipe.json"
    _write_artifact(art)
    # target far from produced 0.51
    rec.write_text(json.dumps({"target_claims": [
        {"key": "threshold", "value": 0.9, "tolerance": {"type": "rel", "value": 0.05}}
    ]}))
    rc = main([
        "verify", "--artifact", str(art), "--recipe", str(rec),
        "--run-id", "r2", "--runs-dir", str(tmp_path / "runs"),
    ])
    assert rc == 1
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_cli.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.cli'`)

- [ ] **Step 3: CLI 구현**

`src/repro/cli.py`:
```python
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .executor import LocalSubprocessExecutor
from .runstore import RunStore
from .schemas import CodeArtifact, TargetClaim
from .verifier import verify


def _load_claims(recipe_path: str) -> list[TargetClaim]:
    data = json.loads(Path(recipe_path).read_text())
    return [TargetClaim.model_validate(c) for c in data["target_claims"]]


def cmd_verify(args: argparse.Namespace) -> int:
    artifact = CodeArtifact.model_validate_json(Path(args.artifact).read_text())
    claims = _load_claims(args.recipe)
    store = RunStore(Path(args.runs_dir))
    run_dir = store.run_dir(args.run_id)

    executor = LocalSubprocessExecutor(timeout_s=args.timeout)
    result = executor.run(artifact, run_dir)
    verdict = verify(result, claims)

    store.save(args.run_id, "execution_result", result)
    store.save(args.run_id, "verdict", verdict)
    print(verdict.model_dump_json(indent=2))
    return 0 if verdict.status == "reproduced" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="repro")
    sub = parser.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("verify", help="execute a CodeArtifact and score it against a recipe's target_claims")
    v.add_argument("--artifact", required=True, help="path to CodeArtifact JSON")
    v.add_argument("--recipe", required=True, help="path to recipe JSON containing target_claims")
    v.add_argument("--run-id", dest="run_id", default="run1")
    v.add_argument("--runs-dir", dest="runs_dir", default="runs")
    v.add_argument("--timeout", type=float, default=60.0)
    v.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_cli.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: 전체 스위트 + 콘솔 스크립트 확인**

Run: `.venv/bin/pytest -v && .venv/bin/repro verify --help`
Expected: 전체 PASS, `--help`가 verify 사용법 출력

- [ ] **Step 6: 커밋**

```bash
git add src/repro/cli.py tests/test_cli.py
git commit -m "feat: add repro verify CLI wiring executor and verifier"
```

---

## Done Criteria (Plan 1)

- `.venv/bin/pytest`가 전부 통과한다 (smoke + schemas + verifier + executor + runstore + cli).
- `repro verify --artifact <a.json> --recipe <r.json>`가 손으로 쓴 아티팩트를 실행하고 `runs/<id>/`에 `execution_result.json`·`verdict.json`을 남기며, `reproduced`면 exit 0을 반환한다.
- 모든 모듈 간 통신이 pydantic 스키마 + 디스크 JSON으로만 이루어진다.
- 출력 계약(`output_keys` ↔ `target_claims.key`)과 tolerance 채점이 결정론적으로 검증된다.

## 다음 단계 (이 플랜 범위 밖)
- **Plan 2 — LLM 모듈**: Ingestor (PDF→PaperDoc), Recipe Extractor (PaperDoc→Recipe), Implementer (Recipe→CodeArtifact). 시드 논문 `arXiv:cond-mat/0007300` 골든 픽스처.
- **Plan 3 — Orchestrator & E2E**: 수리 루프·실패 라우팅·예산·attempt log, 시드 논문 end-to-end 완주.
- **Executor 확장**: Docker/GPU 실행기(`Executor` 프로토콜 구현), 의존성 자동 설치.
