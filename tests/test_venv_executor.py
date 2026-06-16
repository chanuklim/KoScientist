import json
import subprocess
import sys

import pytest

from repro.executor import VenvExecutor, _canonical_dep_name, _resolve_entrypoint
from repro.schemas import CodeArtifact, EnvSpec


def _artifact(files=None, deps=None, output_keys=("x",)):
    return CodeArtifact(
        files=files or {"main.py": _RESULTS_SCRIPT},
        entrypoint="python main.py",
        env_spec=EnvSpec(deps=list(deps or [])),
        output_keys=list(output_keys),
    )


_RESULTS_SCRIPT = (
    "import json, os\n"
    "with open(os.environ['REPRO_RESULTS_PATH'], 'w') as f:\n"
    "    json.dump({'x': 1.5}, f)\n"
)


def test_canonical_dep_name_strips_specifiers_and_extras():
    assert _canonical_dep_name("numpy>=1.20") == "numpy"
    assert _canonical_dep_name("SciPy") == "scipy"
    assert _canonical_dep_name("requests[security]==2.0") == "requests"
    assert _canonical_dep_name("ruamel_yaml") == "ruamel-yaml"
    assert _canonical_dep_name(" networkx ~= 3.0 ") == "networkx"


def test_resolve_entrypoint_honors_interpreter_override():
    cmd = _resolve_entrypoint("python main.py --n 10", interpreter="/some/venv/bin/python")
    assert cmd.startswith("/some/venv/bin/python")
    assert cmd.endswith("main.py --n 10")


def test_resolve_entrypoint_default_unchanged():
    assert _resolve_entrypoint("python m.py").startswith(sys.executable)
    assert _resolve_entrypoint("bash run.sh") == "bash run.sh"


def test_venv_executor_default_timeout_is_300(tmp_path):
    ex = VenvExecutor(tmp_path / "venv")
    assert ex.timeout_s == 300.0


def test_pip_failure_is_infra_error(tmp_path, monkeypatch):
    ex = VenvExecutor(tmp_path / "venv")
    monkeypatch.setattr(ex, "_missing_dists", lambda names: ["nonexistent-dep"])
    monkeypatch.setattr(
        ex, "_pip_install",
        lambda specs: subprocess.CompletedProcess([], returncode=1, stdout="", stderr="boom"),
    )
    result = ex.run(_artifact(deps=["nonexistent-dep"]), tmp_path / "run")
    assert result.status == "infra_error"
    assert "pip" in result.logs.stderr


def test_offline_missing_dep_is_infra_error_without_pip(tmp_path, monkeypatch):
    ex = VenvExecutor(tmp_path / "venv", offline=True)
    monkeypatch.setattr(ex, "_missing_dists", lambda names: ["somepkg"])

    def _no_pip(specs):  # pragma: no cover - must never run
        raise AssertionError("pip must not be called in offline mode")

    monkeypatch.setattr(ex, "_pip_install", _no_pip)
    result = ex.run(_artifact(deps=["somepkg"]), tmp_path / "run")
    assert result.status == "infra_error"
    assert "offline" in result.logs.stderr


def test_venv_creation_failure_is_infra_error(tmp_path, monkeypatch):
    ex = VenvExecutor(tmp_path / "venv")
    monkeypatch.setattr(
        ex, "_create_venv",
        lambda: subprocess.CompletedProcess([], returncode=1, stdout="", stderr="no venv"),
    )
    result = ex.run(_artifact(), tmp_path / "run")
    assert result.status == "infra_error"
    assert "venv" in result.logs.stderr


def test_path_traversal_rejected(tmp_path):
    ex = VenvExecutor(tmp_path / "venv")
    art = _artifact(files={"../escape.py": "x = 1", "main.py": _RESULTS_SCRIPT})
    result = ex.run(art, tmp_path / "run")
    assert result.status == "infra_error"
    assert "traversal" in result.logs.stderr


# Integration tests: create a real venv (stdlib only, no network). ~seconds, not marked slow.

@pytest.fixture(scope="module")
def real_venv_executor(tmp_path_factory):
    base = tmp_path_factory.mktemp("venvex")
    return VenvExecutor(base / "venv", timeout_s=30.0, offline=True), base


def test_stdlib_artifact_runs_in_real_venv(real_venv_executor):
    ex, base = real_venv_executor
    result = ex.run(_artifact(), base / "run1")
    assert result.status == "ok", result.logs.stderr
    assert result.produced == {"x": 1.5}
    assert (ex.env_dir / "bin" / "python").exists()


def test_venv_is_reused_across_attempts(real_venv_executor):
    ex, base = real_venv_executor
    marker = ex.env_dir / "marker.txt"
    marker.write_text("keep")
    result = ex.run(_artifact(), base / "run2")
    assert result.status == "ok"
    assert marker.exists()  # second run did not recreate the env


def test_no_api_key_leaks_into_artifact_env(real_venv_executor, monkeypatch):
    ex, base = real_venv_executor
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    script = (
        "import json, os\n"
        "with open(os.environ['REPRO_RESULTS_PATH'], 'w') as f:\n"
        "    json.dump({'leaked': 1.0 if 'OPENAI_API_KEY' in os.environ else 0.0}, f)\n"
    )
    art = _artifact(files={"main.py": script}, output_keys=("leaked",))
    result = ex.run(art, base / "run3")
    assert result.status == "ok"
    assert result.produced == {"leaked": 0.0}


def test_common_stack_dep_visible_via_system_site_packages(real_venv_executor):
    # offline executor with a dep that exists in the host env (pydantic is a core
    # dependency of this repo) -> probe finds it, no pip, runs fine
    ex, base = real_venv_executor
    art = _artifact(deps=["pydantic"])
    result = ex.run(art, base / "run4")
    assert result.status == "ok", result.logs.stderr
