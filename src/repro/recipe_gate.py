from __future__ import annotations

import math

from pydantic import BaseModel, Field

from .schemas import ReproductionRecipe

# Tolerances and claims are never modified here: the gate only decides whether a
# recipe is trustworthy enough to spend reproduce budget on. A failed gate is a
# recipe-stage failure, excluded from reproduce metrics rather than counted as a
# reproduction failure.

_MAX_REL_TOLERANCE = 0.5
_ECHO_REL_TOL = 1e-9
# A recipe is "under-specified" when the paper leaves too many parameters without
# a concrete value — reproducing it would mean guessing, which the dev-70 triage
# showed is the dominant cause of plausible-but-wrong results.
_MIN_UNSTATED_ABS = 3
_MIN_UNSTATED_FRAC = 0.5


class GateResult(BaseModel):
    passed: bool
    reasons: list[str] = Field(default_factory=list)  # machine-readable codes
    details: dict[str, str] = Field(default_factory=dict)  # code -> human explanation


def _parameter_floats(recipe: ReproductionRecipe) -> list[float]:
    out: list[float] = []
    for p in recipe.parameters:
        try:
            out.append(float(p.value))
        except ValueError:
            pass  # "exponential", "[1,2,3]", ... — not comparable to a claim value
    return out


def gate_recipe(recipe: ReproductionRecipe) -> GateResult:
    """Cheap automatic quality checks on an extracted recipe (no LLM, no I/O)."""
    reasons: dict[str, str] = {}

    if not recipe.target_claims:
        reasons["no_target_claims"] = "recipe has no target_claims to verify against"

    nonfinite = [
        c.key
        for c in recipe.target_claims
        if not (math.isfinite(c.value) and math.isfinite(c.tolerance.value))
    ]
    if nonfinite:
        reasons["nonfinite_claim"] = f"non-finite value or tolerance for: {', '.join(nonfinite)}"

    if recipe.confidence:
        if all(v == "low" for v in recipe.confidence.values()):
            reasons["all_low_confidence"] = "extractor rated every field low-confidence"
        elif recipe.confidence.get("target_claims") == "low":
            reasons["all_low_confidence"] = "extractor rated target_claims low-confidence"

    suspicious = []
    for c in recipe.target_claims:
        if c.tolerance.value <= 0:
            suspicious.append(f"{c.key}: tolerance {c.tolerance.value} <= 0")
        elif c.tolerance.type == "rel" and c.tolerance.value > _MAX_REL_TOLERANCE:
            suspicious.append(f"{c.key}: rel tolerance {c.tolerance.value} > {_MAX_REL_TOLERANCE}")
        elif c.tolerance.type == "rel" and c.value == 0.0:
            # rel tolerance is undefined at zero; the verifier falls back to abs,
            # which is almost never what the extractor intended
            suspicious.append(f"{c.key}: rel tolerance on a zero-valued target")
    if suspicious:
        reasons["suspicious_tolerance"] = "; ".join(suspicious)

    # Recipe-level analog of the echo critic: a "result" numerically identical to
    # an input parameter is most likely an input knob misfiled as a claim.
    param_values = _parameter_floats(recipe)
    echoes = [
        c.key
        for c in recipe.target_claims
        if c.value != 0.0  # zero matches prove nothing (cf. critic zero exemption)
        and any(math.isclose(c.value, pv, rel_tol=_ECHO_REL_TOL) for pv in param_values if pv != 0.0)
    ]
    if echoes:
        reasons["claim_echoes_parameter"] = (
            f"claim value equals an input parameter for: {', '.join(echoes)}"
        )

    unstated = [p.name for p in recipe.parameters if not p.stated and not p.free]
    n_params = len(recipe.parameters)
    if len(unstated) >= _MIN_UNSTATED_ABS or (
        len(unstated) >= 2 and len(unstated) >= _MIN_UNSTATED_FRAC * n_params
    ):
        reasons["under_specified"] = (
            f"{len(unstated)} required parameter(s) have no stated value "
            f"(would require guessing), of {n_params} total: {', '.join(unstated)}"
        )

    return GateResult(passed=not reasons, reasons=sorted(reasons), details=reasons)
