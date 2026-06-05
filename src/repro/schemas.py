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
    # "unreproducible" is reserved for the Orchestrator (Plan 3); verify() never emits it.
    status: Literal["reproduced", "partial", "failed", "unreproducible"]
    report: str = ""
