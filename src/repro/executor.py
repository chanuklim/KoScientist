from __future__ import annotations

import json
import os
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


def _resolve_entrypoint(entrypoint: str) -> str:
    """Resolve a bare ``python``/``python3`` launcher to the current interpreter.

    The MVP executor runs in the current environment, so a generated artifact's
    ``python main.py`` must use the interpreter that actually has the deps
    installed (and is reliably present), not whatever bare ``python`` resolves to
    on PATH — which is often missing in venv/CI shells."""
    try:
        parts = shlex.split(entrypoint)
    except ValueError:
        return entrypoint  # unparseable (e.g. unbalanced quotes); run verbatim
    if parts and parts[0] in ("python", "python3"):
        parts[0] = sys.executable
        return shlex.join(parts)
    return entrypoint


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
        # Resolve to an absolute path: the subprocess runs with cwd=run_dir, so a
        # relative REPRO_RESULTS_PATH would be written relative to run_dir (wrong
        # place) and we would never find it. Absolute keeps it correct regardless
        # of the artifact code's working directory.
        run_dir = Path(run_dir).resolve()
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            base = run_dir
            for rel, content in artifact.files.items():
                fp = run_dir / rel
                # artifact.files may be LLM-generated; reject writes outside run_dir
                if not fp.resolve().is_relative_to(base):
                    raise ValueError(f"path traversal detected in artifact file: {rel!r}")
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(content)
            results_path = run_dir / "results.json"
            env = {k: os.environ[k] for k in _ENV_WHITELIST if k in os.environ}
            env["REPRO_RESULTS_PATH"] = str(results_path)
        except Exception as exc:  # filesystem/setup failure -> infra
            return ExecutionResult(status="infra_error", logs=Logs(stderr=str(exc)))

        start = time.monotonic()
        try:
            proc = subprocess.run(
                _resolve_entrypoint(artifact.entrypoint),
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

        if not isinstance(raw, dict):  # output contract: results.json must be a JSON object
            return ExecutionResult(
                status="runtime_error",
                logs=Logs(stdout=proc.stdout, stderr=proc.stderr + "\n[executor] results.json is not a JSON object"),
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
