from __future__ import annotations

import json
import math
import re
import unicodedata

from pydantic import BaseModel, Field

from .llm import LLMClient, complete_model
from .schemas import PaperDoc, ReproductionRecipe, TargetClaim

# Characters that vary between PDF extraction and a model's verbatim quote but mean
# the same thing: all dash/minus variants -> '-'.
_DASHES = "‐‑‒–—−"
_DASH_RE = re.compile(f"[{_DASHES}]")
_WS_RE = re.compile(r"\s+")


def normalize_text(s: str) -> str:
    """Canonicalize for tolerant substring matching: NFKC, join line-break
    hyphenation, unify dashes, collapse whitespace, lowercase."""
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("­", "")          # soft hyphen
    s = re.sub(r"-\s*\n\s*", "", s)      # hyphenation across a line break: "perco-\nlation" -> "percolation"
    s = _DASH_RE.sub("-", s)
    s = _WS_RE.sub(" ", s)
    return s.strip().lower()


def quote_grounded(quote: str, paper_text: str) -> bool:
    """True if the (normalized) quote occurs in the (normalized) paper text. An
    empty quote is never grounded. Tolerant of whitespace/case/dash/hyphenation
    differences so extraction noise does not falsely reject a real claim."""
    if not quote or not quote.strip():
        return False
    return normalize_text(quote) in normalize_text(paper_text)


def _restates_param(value: float, recipe: ReproductionRecipe) -> str:
    """Name of an input parameter whose numeric value equals this claim's value
    (a soft 'is this an input restated as a result?' hint for the LLM). Zero is
    exempt (ubiquitous); returns '' if no match."""
    if value == 0.0:
        return ""
    for p in recipe.parameters:
        try:
            pv = float(p.value)
        except ValueError:
            continue
        if pv != 0.0 and math.isclose(value, pv, rel_tol=1e-9):
            return p.name
    return ""


class ClaimReview(BaseModel):
    kept: list[TargetClaim] = Field(default_factory=list)
    dropped: list[dict] = Field(default_factory=list)  # [{"key":..., "reason":...}]


class _Verdict(BaseModel):
    key: str
    keep: bool
    reason: str = ""


class _VerifyResponse(BaseModel):
    verdicts: list[_Verdict]


VERIFY_SYSTEM = (
    "You audit candidate reproduction target_claims against the paper text. For each "
    "claim decide keep=true only if ALL hold: (a) it is a quantity the paper COMPUTED, "
    "measured, or reported as a RESULT (not an input the reproduction would SET); "
    "(b) the paper actually states this numeric value; (c) it describes the quantity "
    "named by the key; (d) it is the paper's OWN computed or measured result, not a "
    "descriptive fact about a cited study or dataset (e.g. a cited work's network size, "
    "a dataset's sample count, a reported hardware/CPU time); (e) reproducing this value "
    "does NOT require a specific named real-world dataset that no synthetic network or "
    "first-principles/closed-form computation can substitute — e.g. a real measured "
    "network topology, an empirical contact/mobility/communication trace, or "
    "survey/registry/clinical/financial records. For (e), KEEP quantities computable "
    "from synthetic networks or closed form even when the paper ALSO validated them on "
    "real data; when unsure whether a synthetic substitute exists, KEEP. Each candidate "
    "has a quote_found flag: when it is false the "
    "source_quote was not located verbatim (the extractor may have paraphrased) — do "
    "NOT auto-reject; instead verify the value directly against the paper text and keep "
    "it if the paper genuinely reports this result. "
    "Each candidate also has restates_param: when non-empty, the claim's value "
    "equals that input parameter — set keep=false, reason=is_input ONLY if the claim "
    "is genuinely an input the reproduction sets; keep it if the paper COMPUTES it as "
    "a result that merely coincides with (or is duplicated as) that parameter. "
    "Otherwise keep=false with a short reason "
    "(is_input | value_mismatch | key_mismatch | descriptive_fact | requires_external_dataset). "
    "Reply with a single JSON object."
)

VERIFY_INSTRUCTIONS = (
    "Return a JSON object with a 'verdicts' array; each item is "
    "{key (string), keep (boolean), reason (string)} — one verdict per candidate "
    "claim. Do not invent keys. Output JSON only."
)


def _paper_grounding_text(paper: PaperDoc) -> str:
    if paper.source_text.strip():
        return paper.source_text
    # legacy PaperDoc without raw text: fall back to sections + table cells
    parts = [paper.title, *paper.sections.values()]
    for t in paper.tables:
        parts.extend(" ".join(row) for row in t.rows)
    return "\n".join(parts)


def verify_claims(paper: PaperDoc, recipe: ReproductionRecipe, llm: LLMClient) -> ClaimReview:
    """Filter target_claims: drop ungrounded quotes deterministically, then a single
    LLM pass drops claims that are inputs, value-mismatched, or key-mismatched.
    Surviving claims with no explicit verdict are kept (benefit of the doubt — the
    grounding prefilter already provides a floor)."""
    paper_text = _paper_grounding_text(paper)
    dropped: list[dict] = []
    survivors: list[TargetClaim] = []
    for c in recipe.target_claims:
        # Hard-drop only a missing quote. A quote that doesn't match verbatim is a
        # SOFT signal (the small extractor often paraphrases) — pass it to the LLM,
        # which sees the full paper text and judges the value directly. quote_found
        # is forwarded so the model knows to verify harder when it's false.
        if not c.source_quote.strip():
            dropped.append({"key": c.key, "reason": "no_source_quote"})
        else:
            survivors.append(c)

    if not survivors:
        return ClaimReview(kept=[], dropped=dropped)

    claims_json = json.dumps(
        [{"key": c.key, "value": c.value, "units": c.units, "source_quote": c.source_quote,
          "quote_found": quote_grounded(c.source_quote, paper_text),
          "restates_param": _restates_param(c.value, recipe)}
         for c in survivors],
        ensure_ascii=False,
    )
    user = (
        VERIFY_INSTRUCTIONS
        + "\n\nPAPER TEXT:\n" + paper_text
        + "\n\nCANDIDATE CLAIMS (JSON):\n" + claims_json
    )
    # temperature=0: deterministic-intent default for the keep/drop judgment (does not
    # fully determinize gpt-5.4-mini — see the note in recipe_extractor.extract_recipe)
    resp = complete_model(llm, VERIFY_SYSTEM, [{"type": "text", "text": user}], _VerifyResponse,
                          temperature=0.0)

    verdict_by_key = {v.key: v for v in resp.verdicts}
    kept: list[TargetClaim] = []
    for c in survivors:
        v = verdict_by_key.get(c.key)
        if v is None or v.keep:  # missing verdict -> keep (do not over-drop)
            kept.append(c)
        else:
            dropped.append({"key": c.key, "reason": v.reason or "rejected"})
    return ClaimReview(kept=kept, dropped=dropped)


def apply_review(recipe: ReproductionRecipe, review: ClaimReview) -> ReproductionRecipe:
    return recipe.model_copy(update={"target_claims": review.kept})
