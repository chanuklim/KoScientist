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
    "target_claims MUST contain ONLY quantities the paper itself computed, measured, "
    "or reported as RESULTS (e.g. a critical threshold, a giant-component size, a "
    "critical exponent, a mean cluster size). Do NOT put input or control values "
    "that a reproduction would SET rather than COMPUTE into target_claims (e.g. "
    "degree-distribution parameters, occupation/removal probabilities, system size, "
    "number of simulation realizations, axis ranges) — those go in parameters or "
    "inputs, never in target_claims. Test: a target_claim is something the "
    "reproduction would be WRONG about if its computed value did not match; if the "
    "reproduction simply sets the value as a knob, it is NOT a target_claim. Choose "
    "a sensible numeric tolerance per claim. "
    "Never restate a target_claim's numeric value anywhere outside target_claims "
    "(not in parameters, inputs, assumptions, or names) — downstream verification is blind. "
    "Output JSON only.\n\nPAPERDOC JSON:\n"
)


def extract_recipe(paper: PaperDoc, llm: LLMClient) -> ReproductionRecipe:
    user_parts = [{"type": "text", "text": EXTRACT_INSTRUCTIONS + paper.model_dump_json(indent=2)}]
    return complete_model(llm, EXTRACT_SYSTEM, user_parts, ReproductionRecipe)
