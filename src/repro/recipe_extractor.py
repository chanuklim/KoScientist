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
    "(string), parameters (array of {name, value, units, stated:boolean, free:boolean}), inputs (array of "
    "{name, source, how_to_obtain}), target_claims (array of {key, value:number, "
    "units, tolerance:{type:'rel'|'abs', value:number}, source, source_quote, "
    "definition, conditions, importance:'primary'|'secondary'}), assumptions (array of "
    "strings), confidence (object mapping field name -> 'low'|'med'|'high'). "
    "target_claims MUST contain ONLY quantities the paper itself computed, measured, "
    "or reported as RESULTS (e.g. a critical threshold, a giant-component size, a "
    "critical exponent, a mean cluster size). Do NOT put input or control values "
    "that a reproduction would SET rather than COMPUTE into target_claims (e.g. "
    "degree-distribution parameters, occupation/removal probabilities, system size, "
    "number of simulation realizations, network/dataset sizes, link counts, axis "
    "ranges) — those go in parameters or inputs, never in target_claims. Test: a "
    "target_claim is something the reproduction would be WRONG about if its computed "
    "value did not match; if the reproduction simply sets the value as a knob, or it "
    "merely describes the studied system or dataset, it is NOT a target_claim. "
    "Select 2 to 6 claims: the paper's headline numeric results, nothing more. "
    "Take claim values from numbers STATED in the text or tables; use a figure "
    "reading only if the value is clearly annotated there, and rate such a claim's "
    "confidence low. For each claim, re-check the value against the exact sentence "
    "or table cell named in its source — never pair a key with a number that "
    "belongs to a different quantity. Set source_quote to the EXACT verbatim text "
    "(a sentence or table cell, copied word for word from the paper) that states "
    "this value; if you cannot quote the paper verbatim for a value, do not include "
    "that claim. Each claim must be a single finite number a "
    "program can compute and compare within a tolerance. The tolerance value MUST "
    "be positive (never 0); match it to the precision the paper reports (typically "
    "rel 0.01-0.1, or abs at the last reported digit). Conceptual or qualitative "
    "statements (formulas, scaling forms, trends, directions) are NOT target_claims. "
    "For each parameter, put the CONCRETE numeric value the paper states (in text "
    "or a table) into value and set stated:true (free:false). If the paper does NOT "
    "state a concrete value, set stated:false and put a short description in value — "
    "never invent or guess a number — and set free:true if the reproduction may "
    "freely choose it (a sweep/control/limit variable such as system size, number of "
    "realizations, lattice size, an axis the paper varies, or a limit like N->infinity), "
    "or free:false if it is a specific constant the paper used but did not state. "
    "A parameter the paper VARIES — plotted on a figure axis, swept, or iterated across "
    "panels — is a control variable: set free:true (stated:false); do not pin it to a single "
    "value even if one figure uses a specific value. "
    "For each claim set definition to a short description of WHAT the quantity is — "
    "its normalization, sign convention, units, whether it is a ratio or a count, and "
    "how it is measured or computed — so a reproducer computes the right thing. The "
    "definition MUST NOT contain the numeric value or its magnitude. "
    "For each claim also set conditions to the fixed INPUT values that pin THIS specific "
    "result — e.g. the figure-panel settings or parameters held at particular values to "
    "produce this number (inputs only, never the result value); leave it empty if the claim "
    "uses the recipe's general parameters with no special per-claim setup. "
    "Never restate a target_claim's numeric value anywhere outside target_claims "
    "(not in parameters, inputs, assumptions, or names) — downstream verification is blind. "
    "Mark a claim 'primary' if it is a headline result of the paper, 'secondary' "
    "if it is a supporting, derived, or example number. "
    "Output JSON only.\n\nPAPERDOC JSON:\n"
)


def extract_recipe(paper: PaperDoc, llm: LLMClient) -> ReproductionRecipe:
    user_parts = [{"type": "text", "text": EXTRACT_INSTRUCTIONS + paper.model_dump_json(indent=2)}]
    return complete_model(llm, EXTRACT_SYSTEM, user_parts, ReproductionRecipe)
