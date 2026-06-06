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
    "REPRO_RESULTS_PATH, using EXACTLY these keys (each value must be a JSON number, "
    "not a string): __KEYS__. "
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


def implement_recipe(recipe: ReproductionRecipe, llm: LLMClient, *, feedback: str | None = None) -> CodeArtifact:
    output_keys = [c.key for c in recipe.target_claims]
    keys_text = ", ".join(output_keys) or "(no target claims)"
    instructions = IMPLEMENT_INSTRUCTIONS.replace("__KEYS__", keys_text)
    text = instructions + recipe.model_dump_json(indent=2)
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
