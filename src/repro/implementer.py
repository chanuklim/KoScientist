from __future__ import annotations

import json
import re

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
    "REPRO_RESULTS_PATH, using EXACTLY these keys (each value must be a JSON number, "
    "not a string): __KEYS__. "
    "The expected numeric results are withheld for blind verification — you are NOT "
    "given them and must COMPUTE each value from the governing model and numerical "
    "method. Never guess or hardcode result values. "
    "Before writing each result, sanity-check it: every value must be finite and in a "
    "physically sensible range and sign (e.g. probabilities and fractions in [0, 1]; a "
    "reported positive exponent stays positive); a non-finite, diverging, or "
    "degenerate-zero result means the method is wrong — re-derive it. Do not substitute "
    "a textbook-default constant (such as 0.5 or a round integer exponent) for a quantity "
    "the paper actually computes — compute it. "
    "Each target_claim may carry conditions — the fixed input values for that specific "
    "result (e.g. a figure panel's settings); when present, set those inputs to the stated "
    "values when computing that claim (different claims may need different conditions). "
    "The program must finish within about 300 seconds on a laptop CPU — choose "
    "system sizes, grid resolutions, and realization counts accordingly. "
    "Stochastic Monte-Carlo simulation converges slowly and risks timing out; "
    "prefer analytic or deterministic fixed-point / numerical solutions, and only "
    "if simulation is unavoidable, verify convergence before increasing size. "
    "A parameter with \"free\": true is not fixed by the paper — choose a sensible "
    "standard value (e.g. a large system size, enough realizations); the target "
    "results are typically asymptotic/limit values; use a value large enough that the result has converged. "
    "When a target_claim includes a definition, it describes exactly what the "
    "quantity is — its normalization, sign convention, units, and how it is "
    "measured/computed; implement that result to match its definition precisely. "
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


def _blinded_recipe_json(recipe: ReproductionRecipe) -> str:
    """Serialize the recipe with target values withheld (blind verification).

    The implementer gets each claim's key/units/source (what to compute) but never
    the expected value or tolerance — otherwise the cheapest 'reproduction' is
    echoing the answer. Exact restatements of withheld values elsewhere in the
    recipe (parameters, assumptions, ...) are masked too."""
    data = recipe.model_dump()
    data["target_claims"] = [
        {"key": c.key, "units": c.units, "source": c.source, "definition": c.definition,
         "conditions": c.conditions}
        for c in recipe.target_claims
    ]
    text = json.dumps(data, indent=2, ensure_ascii=False)
    for c in recipe.target_claims:
        tokens = {str(c.value)}
        g = f"{c.value:g}"
        # A bare-integer token (value=3.0 -> "3") would scrub every standalone 3
        # in the recipe (figure numbers, dimensions, counts). Only scrub the :g
        # form when it carries a decimal point or exponent; the str() form still
        # masks exact restatements, and the extractor prompt bans restating values.
        if "." in g or "e" in g or "E" in g:
            tokens.add(g)
        for token in tokens:
            # token-boundary replace so 0.5 never corrupts 10.5
            text = re.sub(rf"(?<![\w.]){re.escape(token)}(?![\w.])", "[withheld]", text)
    return text


def implement_recipe(recipe: ReproductionRecipe, llm: LLMClient, *,
                     feedback: str | None = None, plan=None) -> CodeArtifact:
    output_keys = [c.key for c in recipe.target_claims]
    keys_text = ", ".join(output_keys) or "(no target claims)"
    instructions = IMPLEMENT_INSTRUCTIONS.replace("__KEYS__", keys_text)
    text = instructions + _blinded_recipe_json(recipe)
    if plan is not None:
        text += (
            "\n\nIMPLEMENTATION PLAN (follow it):\nApproach: " + plan.approach
            + "\nSteps:\n" + "\n".join(f"- {s}" for s in plan.steps)
            + "\nPitfalls to avoid:\n" + "\n".join(f"- {p}" for p in plan.pitfalls)
        )
    if feedback:
        text += "\n\nPREVIOUS ATTEMPT FEEDBACK (fix these issues):\n" + feedback
    user_parts = [{"type": "text", "text": text}]

    out = complete_model(llm, IMPLEMENT_SYSTEM, user_parts, ImplementerOutput)
    return CodeArtifact(
        files=out.files,
        entrypoint=out.entrypoint,
        env_spec=EnvSpec(deps=out.deps, gpu=out.gpu),
        output_keys=output_keys,  # invariant: enforced from claims, never trusted to the LLM
    )
