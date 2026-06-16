from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Protocol

from .schemas import CodeArtifact, ExecutionResult, Logs


# Generated code is untrusted: only these parent env vars are passed through.
# Everything else (API keys from .env, tokens, etc.) is withheld.
_ENV_WHITELIST = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL")


def _resolve_entrypoint(entrypoint: str, interpreter: str = sys.executable) -> str:
    """Resolve a bare ``python``/``python3`` launcher to a concrete interpreter.

    A generated artifact's ``python main.py`` must use an interpreter that
    actually has the deps installed (and is reliably present), not whatever bare
    ``python`` resolves to on PATH — which is often missing in venv/CI shells."""
    try:
        parts = shlex.split(entrypoint)
    except ValueError:
        return entrypoint  # unparseable (e.g. unbalanced quotes); run verbatim
    if parts and parts[0] in ("python", "python3"):
        parts[0] = interpreter
        return shlex.join(parts)
    return entrypoint


def _stage_artifact(artifact: CodeArtifact, run_dir: Path) -> Path:
    """Write artifact files under run_dir (traversal-guarded); returns results path.

    run_dir must already be resolved to an absolute path: the subprocess runs
    with cwd=run_dir, so a relative REPRO_RESULTS_PATH would be written relative
    to run_dir (wrong place) and we would never find it."""
    run_dir.mkdir(parents=True, exist_ok=True)
    for rel, content in artifact.files.items():
        fp = run_dir / rel
        # artifact.files may be LLM-generated; reject writes outside run_dir
        if not fp.resolve().is_relative_to(run_dir):
            raise ValueError(f"path traversal detected in artifact file: {rel!r}")
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content)
    return run_dir / "results.json"


def _child_env(results_path: Path, prepend_path: str | None = None) -> dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_WHITELIST if k in os.environ}
    if prepend_path:
        env["PATH"] = prepend_path + os.pathsep + env.get("PATH", "")
    env["REPRO_RESULTS_PATH"] = str(results_path)
    return env


def _run_and_collect(
    cmd: str,
    run_dir: Path,
    env: dict[str, str],
    timeout_s: float,
    output_keys: list[str],
    results_path: Path,
) -> ExecutionResult:
    """Run the entrypoint and enforce the output contract on results.json."""
    start = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(run_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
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

    if not isinstance(raw, dict):  # output contract: results.json must be a JSON object
        return ExecutionResult(
            status="runtime_error",
            logs=Logs(stdout=proc.stdout, stderr=proc.stderr + "\n[executor] results.json is not a JSON object"),
            resource_use={"wall_time": wall},
        )

    produced: dict[str, float] = {}
    for key in output_keys:
        if key in raw:
            try:
                produced[key] = float(raw[key])
            except (TypeError, ValueError):
                pass  # non-numeric declared output is dropped; Verifier treats as missing
    return ExecutionResult(status="ok", produced=produced, logs=logs, resource_use={"wall_time": wall})


class Executor(Protocol):
    def run(self, artifact: CodeArtifact, run_dir: Path) -> ExecutionResult:
        ...


class LocalSubprocessExecutor:
    """Runs the artifact entrypoint in a subprocess. The artifact must write its
    declared output_keys to the JSON file at $REPRO_RESULTS_PATH (output contract).

    NOTE: This executor assumes dependencies are already available in the current
    environment. Use VenvExecutor when artifacts may declare extra deps."""

    def __init__(self, timeout_s: float = 60.0):
        self.timeout_s = timeout_s

    def run(self, artifact: CodeArtifact, run_dir: Path) -> ExecutionResult:
        run_dir = Path(run_dir).resolve()
        try:
            results_path = _stage_artifact(artifact, run_dir)
            env = _child_env(results_path)
        except Exception as exc:  # filesystem/setup failure -> infra
            return ExecutionResult(status="infra_error", logs=Logs(stderr=str(exc)))
        return _run_and_collect(
            _resolve_entrypoint(artifact.entrypoint),
            run_dir, env, self.timeout_s, artifact.output_keys, results_path,
        )


# Canonical pip name: first token before any extras/version specifier, lowercased,
# underscores normalized to dashes (PEP 503).
_DEP_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")

# Probe which distributions are importable inside the venv (incl. system site
# packages). Runs with the venv's python so the answer matches what the artifact
# will actually see.
_PROBE_SCRIPT = (
    "import importlib.metadata as md, json, sys\n"
    "missing = []\n"
    "for n in json.loads(sys.argv[1]):\n"
    "    try:\n"
    "        md.distribution(n)\n"
    "    except md.PackageNotFoundError:\n"
    "        missing.append(n)\n"
    "print(json.dumps(missing))\n"
)


def _canonical_dep_name(spec: str) -> str:
    m = _DEP_NAME_RE.match(spec)
    name = m.group(1) if m else spec.strip()
    return name.lower().replace("_", "-")


class VenvExecutor:
    """Executor with per-paper dependency isolation.

    Lazily creates one venv at env_dir (shared across repair attempts of the same
    paper), so the host's preinstalled scientific stack (`pip install -e .[bench]`)
    is visible at zero per-paper cost. Visibility needs two mechanisms because
    --system-site-packages only exposes the BASE interpreter's site-packages: a
    .pth file additionally links the invoking environment's own site-packages
    (the project .venv where the bench stack lives). Extra deps declared by the
    artifact are pip-installed into the venv before running.

    Any environment problem (venv creation, dep probe, pip failure/timeout, or a
    missing dep in offline mode) returns infra_error WITHOUT executing the
    artifact: dependency trouble must never pollute the science metrics as a
    runtime_error or numeric_mismatch.

    The artifact subprocess keeps the same env whitelist as
    LocalSubprocessExecutor — API keys are never passed to artifact code or pip."""

    def __init__(
        self,
        env_dir: Path,
        *,
        timeout_s: float = 300.0,
        install_timeout_s: float = 300.0,
        offline: bool = False,
    ):
        self.env_dir = Path(env_dir).resolve()
        self.timeout_s = timeout_s
        self.install_timeout_s = install_timeout_s
        self.offline = offline

    @property
    def _python(self) -> Path:
        return self.env_dir / "bin" / "python"

    def _create_venv(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "venv", "--system-site-packages", str(self.env_dir)],
            capture_output=True, text=True, timeout=self.install_timeout_s,
        )

    def _link_host_site_packages(self) -> None:
        """Expose the invoking environment's site-packages inside the paper venv.

        --system-site-packages points at the base interpreter, so packages
        installed in the project venv (the [bench] stack) would otherwise be
        invisible to artifact code."""
        import site

        host_paths = [p for p in site.getsitepackages() if Path(p).is_dir()]
        sp = self.env_dir / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
        if host_paths and sp.is_dir():
            (sp / "_host_stack.pth").write_text("\n".join(host_paths) + "\n")

    def _missing_dists(self, names: list[str]) -> list[str]:
        proc = subprocess.run(
            [str(self._python), "-c", _PROBE_SCRIPT, json.dumps(names)],
            capture_output=True, text=True, timeout=self.install_timeout_s,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"dep probe failed: {proc.stderr[-500:]}")
        return json.loads(proc.stdout)

    def _pip_install(self, specs: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(self._python), "-m", "pip", "install", "--no-input",
             "--disable-pip-version-check", *specs],
            capture_output=True, text=True, timeout=self.install_timeout_s,
            env=_child_env(self.env_dir / "unused-results.json"),  # no secrets reach pip either
        )

    def _write_freeze(self) -> None:
        try:  # reproducibility metadata only — never fail the run over it
            proc = subprocess.run(
                [str(self._python), "-m", "pip", "freeze"],
                capture_output=True, text=True, timeout=self.install_timeout_s,
            )
            if proc.returncode == 0:
                (self.env_dir / "freeze.txt").write_text(proc.stdout)
        except Exception:
            pass

    def _ensure_env(self, artifact: CodeArtifact) -> ExecutionResult | None:
        """Create the venv and install declared deps; ExecutionResult on failure."""
        if not self._python.exists():
            try:
                proc = self._create_venv()
            except subprocess.TimeoutExpired:
                return ExecutionResult(status="infra_error", logs=Logs(stderr="[venv] creation timed out"))
            if proc.returncode != 0:
                return ExecutionResult(
                    status="infra_error",
                    logs=Logs(stderr=f"[venv] creation failed: {proc.stderr[-2000:]}"),
                )
            self._link_host_site_packages()
            self._write_freeze()

        by_name = {_canonical_dep_name(d): d for d in artifact.env_spec.deps if d.strip()}
        if not by_name:
            return None
        try:
            missing = self._missing_dists(sorted(by_name))
        except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            return ExecutionResult(status="infra_error", logs=Logs(stderr=f"[venv] {exc}"))
        if not missing:
            return None
        if self.offline:
            return ExecutionResult(
                status="infra_error",
                logs=Logs(stderr=f"[venv] offline mode but deps are not available: {', '.join(missing)}"),
            )
        specs = [by_name[n] for n in missing]
        try:
            proc = self._pip_install(specs)
        except subprocess.TimeoutExpired:
            return ExecutionResult(
                status="infra_error",
                logs=Logs(stderr=f"[pip] install timed out for: {', '.join(specs)}"),
            )
        if proc.returncode != 0:
            return ExecutionResult(
                status="infra_error",
                logs=Logs(stderr=f"[pip] install failed for {', '.join(specs)}: {proc.stderr[-2000:]}"),
            )
        self._write_freeze()
        return None

    def run(self, artifact: CodeArtifact, run_dir: Path) -> ExecutionResult:
        run_dir = Path(run_dir).resolve()
        try:
            results_path = _stage_artifact(artifact, run_dir)
        except Exception as exc:
            return ExecutionResult(status="infra_error", logs=Logs(stderr=str(exc)))
        failure = self._ensure_env(artifact)
        if failure is not None:
            return failure
        env = _child_env(results_path, prepend_path=str(self.env_dir / "bin"))
        cmd = _resolve_entrypoint(artifact.entrypoint, interpreter=str(self._python))
        return _run_and_collect(cmd, run_dir, env, self.timeout_s, artifact.output_keys, results_path)
