from __future__ import annotations

from pydantic import BaseModel, Field

from .implementer import _blinded_recipe_json
from .llm import LLMClient, complete_model
from .schemas import ReproductionRecipe

PLAN_SYSTEM = (
    "You plan how to implement a paper's reproduction in code, BEFORE writing any "
    "code. Produce a concrete, method-level plan: how the governing model maps to a "
    "numerical method, the ordered implementation steps, and likely pitfalls "
    "(boundary conditions, convergence tolerance, number of realizations, units, "
    "discretization). The expected numeric results are withheld — plan the METHOD, "
    "never guess result values. Reply with a single JSON object and nothing else."
)

PLAN_INSTRUCTIONS = (
    "Produce a JSON object with keys: approach (string: how the governing model and "
    "numerical method translate into an algorithm), steps (array of strings, the "
    "ordered implementation steps), pitfalls (array of strings: concrete mistakes to "
    "avoid for numerical correctness). Output JSON only.\n\nRECIPE JSON:\n"
)


class ImplementationPlan(BaseModel):
    approach: str
    steps: list[str] = Field(default_factory=list)
    pitfalls: list[str] = Field(default_factory=list)


def make_plan(recipe: ReproductionRecipe, llm: LLMClient) -> ImplementationPlan:
    """A blind, method-level implementation plan. Built from the same blinded recipe
    the implementer sees (target values/tolerances withheld), so the plan can be
    shown to the implementer without breaking blind verification."""
    text = PLAN_INSTRUCTIONS + _blinded_recipe_json(recipe)
    user_parts = [{"type": "text", "text": text}]
    # temperature=0: deterministic-intent default for the blind plan (does not fully
    # determinize gpt-5.4-mini — see the note in recipe_extractor.extract_recipe)
    return complete_model(llm, PLAN_SYSTEM, user_parts, ImplementationPlan, temperature=0.0)
