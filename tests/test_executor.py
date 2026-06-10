import sys
from pathlib import Path

from repro.executor import LocalSubprocessExecutor
from repro.schemas import CodeArtifact


# Use the interpreter running the tests so the entrypoint is portable
# (a bare "python" may not be on PATH in CI/venv shells).
def _artifact(body: str, output_keys, entrypoint=f"{sys.executable} main.py"):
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


def test_runtime_error_when_results_unparseable(tmp_path):
    body = (
        "import os\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write('{not valid json')\n"
    )
    art = _artifact(body, output_keys=["energy"])
    res = LocalSubprocessExecutor().run(art, tmp_path)
    assert res.status == "runtime_error"
    assert "parse error" in res.logs.stderr


def test_runtime_error_when_results_not_object(tmp_path):
    body = (
        "import json, os\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps([1, 2, 3]))\n"
    )
    art = _artifact(body, output_keys=["energy"])
    res = LocalSubprocessExecutor().run(art, tmp_path)
    assert res.status == "runtime_error"
    assert "not a JSON object" in res.logs.stderr


def test_path_traversal_is_rejected(tmp_path):
    run_dir = tmp_path / "run"
    art = CodeArtifact(
        files={"../escape.py": "print('pwned')\n"},
        entrypoint=f"{sys.executable} main.py",
        output_keys=["energy"],
    )
    res = LocalSubprocessExecutor().run(art, run_dir)
    assert res.status == "infra_error"
    assert "path traversal" in res.logs.stderr
    assert not (tmp_path / "escape.py").exists()  # nothing written outside run_dir


def test_relative_run_dir_writes_results_to_correct_place(tmp_path, monkeypatch):
    # Regression: a RELATIVE run_dir + cwd=run_dir made a relative REPRO_RESULTS_PATH
    # resolve to the wrong (nested) location, so results.json was never found.
    # The code reads $REPRO_RESULTS_PATH (which must be absolute) and writes there.
    monkeypatch.chdir(tmp_path)
    body = (
        "import json, os\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': 1.0}))\n"
    )
    art = CodeArtifact(files={"main.py": body}, entrypoint=f"{sys.executable} main.py", output_keys=["x"])
    res = LocalSubprocessExecutor().run(art, Path("runs/r1/attempt_0"))  # relative path
    assert res.status == "ok"
    assert res.produced == {"x": 1.0}
    # no spurious nested "runs" dir created inside the attempt dir
    assert not (tmp_path / "runs/r1/attempt_0/runs").exists()


def test_bare_python_entrypoint_resolves_to_current_interpreter(tmp_path):
    # entrypoint uses a bare "python" launcher (as a real LLM would emit); the
    # executor must resolve it to the running interpreter so it runs even when
    # "python" is not on PATH.
    body = (
        "import json, os\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': 1.0}))\n"
    )
    art = CodeArtifact(files={"main.py": body}, entrypoint="python main.py", output_keys=["x"])
    res = LocalSubprocessExecutor().run(art, tmp_path)
    assert res.status == "ok"
    assert res.produced == {"x": 1.0}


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
