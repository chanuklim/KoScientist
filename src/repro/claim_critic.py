from __future__ import annotations

import json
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
    "(b) the source_quote actually states this numeric value; (c) the quote describes "
    "the quantity named by the key. Otherwise keep=false with a short reason "
    "(is_input | value_mismatch | key_mismatch). Reply with a single JSON object."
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
        if not c.source_quote.strip():
            dropped.append({"key": c.key, "reason": "no_source_quote"})
        elif not quote_grounded(c.source_quote, paper_text):
            dropped.append({"key": c.key, "reason": "quote_not_found"})
        else:
            survivors.append(c)

    if not survivors:
        return ClaimReview(kept=[], dropped=dropped)

    claims_json = json.dumps(
        [{"key": c.key, "value": c.value, "units": c.units, "source_quote": c.source_quote}
         for c in survivors],
        ensure_ascii=False,
    )
    user = (
        VERIFY_INSTRUCTIONS
        + "\n\nPAPER TEXT:\n" + paper_text
        + "\n\nCANDIDATE CLAIMS (JSON):\n" + claims_json
    )
    resp = complete_model(llm, VERIFY_SYSTEM, [{"type": "text", "text": user}], _VerifyResponse)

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
