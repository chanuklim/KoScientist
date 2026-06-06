from __future__ import annotations

from .llm import LLMClient, complete_model
from .schemas import PaperDoc, ReproductionRecipe

EXTRACT_SYSTEM = (
    "You turn a structured PaperDoc into a ReproductionRecipe: the minimal, "
    "concrete plan to reproduce the paper's key results from scratch in code. "
    "Be explicit about anything the paper leaves unstated by listing it under "
    "assumptions, and rate your extraction confidence per field. Reply with a "
    "single JSON object and nothing else."
)

EXTRACT_INSTRUCTIONS = (
    "Produce a JSON object with keys: governing_model (string), numerical_method "
    "(string), parameters (array of {name, value, units}), inputs (array of "
    "{name, source, how_to_obtain}), target_claims (array of {key, value:number, "
    "units, tolerance:{type:'rel'|'abs', value:number}, source}), assumptions (array of "
    "strings), confidence (object mapping field name -> 'low'|'med'|'high'). "
    "target_claims are the specific numbers a reproduction must match; choose a "
    "sensible tolerance per claim. Output JSON only.\n\nPAPERDOC JSON:\n"
)


def extract_recipe(paper: PaperDoc, llm: LLMClient) -> ReproductionRecipe:
    user_parts = [{"type": "text", "text": EXTRACT_INSTRUCTIONS + paper.model_dump_json(indent=2)}]
    return complete_model(llm, EXTRACT_SYSTEM, user_parts, ReproductionRecipe)
