from __future__ import annotations

import json
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


def _coerce_to_str(v):
    """LLM JSON sometimes emits a structured value (dict/list) or a number for a field
    modeled as a free-text string — coerce instead of rejecting the whole recipe:
    dict/list -> compact JSON, other scalars -> str, None -> ""."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


class Tolerance(BaseModel):
    type: Literal["rel", "abs"]
    value: float


class TargetClaim(BaseModel):
    key: str
    value: float
    units: str = ""
    tolerance: Tolerance
    source: str = ""
    # verbatim sentence/table-cell text from the paper stating this value; used to
    # ground the claim (the claim critic checks it appears in the paper). Default ""
    # keeps legacy recipes valid.
    source_quote: str = ""
    # qualitative definition of the quantity (normalization, sign convention, units,
    # ratio-vs-count, how it is measured/computed) — NO numeric value. Passed to the
    # implementer (blind-safe) so it computes the right quantity. Default "" for legacy.
    definition: str = ""
    # fixed INPUT values that pin this specific result (e.g. a figure panel's settings),
    # inputs only — never the result value. Passed to the implementer (blind-safe) so it
    # can set up the right case. Default "" for legacy recipes.
    conditions: str = ""
    importance: Literal["primary", "secondary"] = "primary"

    @field_validator("source", "source_quote", "definition", "conditions", "units", mode="before")
    @classmethod
    def _coerce_text_fields(cls, v):
        return _coerce_to_str(v)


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
    weight: float = 1.0
    echoed: bool = False


class Verdict(BaseModel):
    per_claim: list[ClaimVerdict]
    score: float
    # "unreproducible" is reserved for the Orchestrator (Plan 3); verify() never emits it.
    status: Literal["reproduced", "mostly_reproduced", "partial", "failed", "unreproducible"]
    report: str = ""


class Equation(BaseModel):
    id: str
    latex: str
    context: str = ""


class Table(BaseModel):
    id: str
    caption: str = ""
    rows: list[list[str]] = Field(default_factory=list)


class Figure(BaseModel):
    id: str
    caption: str = ""
    extracted_values: dict[str, float] = Field(default_factory=dict)  # best-effort graph readings

    @field_validator("extracted_values", mode="before")
    @classmethod
    def _keep_only_numeric(cls, v):
        """Figure readings are best-effort by design: models sometimes emit null,
        lists, or strings here. Dropping junk beats failing the whole PaperDoc."""
        if not isinstance(v, dict):
            return {}
        out = {}
        for key, val in v.items():
            if isinstance(val, bool):
                continue
            try:
                out[key] = float(val)
            except (TypeError, ValueError):
                continue
        return out


class PaperDoc(BaseModel):
    paper_id: str
    title: str = ""
    sections: dict[str, str] = Field(default_factory=dict)
    equations: list[Equation] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    figures: list[Figure] = Field(default_factory=list)
    # raw extracted page text (Markdown) the model saw; used to ground claim
    # source_quotes against what the paper actually says. Default "" for legacy docs.
    source_text: str = ""


class Parameter(BaseModel):
    name: str
    value: str  # string keeps "1.0", "exponential", "[1,2,3]" all expressible
    units: str = ""
    # False when the paper does not state a concrete value (value then holds a
    # description, not a number). Default True keeps legacy recipes unchanged.
    stated: bool = True
    # Only meaningful when stated is False: True if the reproduction may freely
    # choose this value (a sweep/control/limit variable like system size or
    # realization count), False if it is a required constant the paper omitted.
    # Default False -> legacy unstated params count as required (current behavior).
    free: bool = False

    @field_validator("value", "units", mode="before")
    @classmethod
    def _coerce_text_fields(cls, v):
        return _coerce_to_str(v)

    @model_validator(mode="after")
    def _free_only_when_unstated(self):
        if self.stated and self.free:
            self.free = False
        return self


class RecipeInput(BaseModel):
    name: str
    source: str = ""
    how_to_obtain: str = ""


class ReproductionRecipe(BaseModel):
    governing_model: str
    numerical_method: str
    parameters: list[Parameter] = Field(default_factory=list)
    inputs: list[RecipeInput] = Field(default_factory=list)
    target_claims: list[TargetClaim] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    # field name -> extraction confidence; surfaces what the agent guessed
    confidence: dict[str, Literal["low", "med", "high"]] = Field(default_factory=dict)


class Budget(BaseModel):
    max_iterations: int = 5
    max_wall_time_s: float = 600.0


class Attempt(BaseModel):
    index: int
    exec_status: str       # mirrors ExecutionResult.status
    verdict_status: str    # mirrors Verdict.status
    score: float
    failure_class: Literal["none", "runtime_error", "numeric_mismatch", "timeout", "infra_error", "suspected_hardcode"]
    repair_feedback: str = ""  # trimmed copy of the feedback handed to the NEXT attempt


class ReproduceResult(BaseModel):
    status: Literal["reproduced", "mostly_reproduced", "partial", "failed", "unreproducible"]
    attempts: list[Attempt] = Field(default_factory=list)
    final_verdict: Optional[Verdict] = None
    final_artifact: Optional[CodeArtifact] = None
    iterations_used: int = 0
    stop_reason: str = ""  # "reproduced" | "budget_iterations" | "budget_time"
