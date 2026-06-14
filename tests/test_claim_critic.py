import json

from repro.claim_critic import (
    ClaimReview,
    apply_review,
    normalize_text,
    quote_grounded,
    verify_claims,
)
from repro.llm import FakeClient
from repro.schemas import PaperDoc, ReproductionRecipe, TargetClaim, Tolerance


# --- fuzzy grounding ---

def test_normalize_collapses_whitespace_and_hyphenation():
    assert normalize_text("the  critical\npoint") == "the critical point"
    assert normalize_text("perco-\nlation") == "percolation"  # line-break hyphenation joined


def test_quote_grounded_tolerant_match():
    text = "We find the percolation threshold p_c = 0.5927 for the lattice."
    assert quote_grounded("percolation threshold p_c = 0.5927", text)
    assert quote_grounded("PERCOLATION   threshold p_c = 0.5927", text)  # case + spacing
    assert not quote_grounded("p_c = 0.999", text)
    assert not quote_grounded("", text)  # empty quote is never grounded


def test_quote_grounded_unicode_minus():
    text = "the exponent is -2.5 in this regime"
    assert quote_grounded("exponent is −2.5", text)  # unicode minus normalized


# --- verify_claims ---

def _paper(source_text):
    return PaperDoc(paper_id="p", sections={"results": source_text}, source_text=source_text)


def _claim(key, value, quote, importance="primary"):
    return TargetClaim(key=key, value=value, tolerance=Tolerance(type="abs", value=0.01),
                       source_quote=quote, importance=importance)


def _recipe(claims):
    return ReproductionRecipe(governing_model="m", numerical_method="n", target_claims=claims)


def _verify_response(verdicts):
    return json.dumps({"verdicts": verdicts})


def test_prefilter_drops_ungrounded_and_empty_quotes():
    paper = _paper("the threshold is 0.5927 here")
    recipe = _recipe([
        _claim("a", 0.5927, "threshold is 0.5927"),     # grounded
        _claim("b", 1.0, ""),                            # empty quote -> drop
        _claim("c", 2.0, "value is 2.0 somewhere else"),  # not in paper -> drop
    ])
    # LLM only sees the grounded survivor 'a' and keeps it
    llm = FakeClient([_verify_response([{"key": "a", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    kept = {c.key for c in review.kept}
    dropped = {d["key"]: d["reason"] for d in review.dropped}
    assert kept == {"a"}
    assert "b" in dropped and "c" in dropped
    assert dropped["b"] == "no_source_quote"
    assert dropped["c"] == "quote_not_found"


def test_llm_drops_input_or_mismatched_claim():
    paper = _paper("we set the system size to 1000 and find p_c = 0.5")
    recipe = _recipe([
        _claim("p_c", 0.5, "find p_c = 0.5"),
        _claim("system_size", 1000.0, "we set the system size to 1000"),
    ])
    llm = FakeClient([_verify_response([
        {"key": "p_c", "keep": True, "reason": ""},
        {"key": "system_size", "keep": False, "reason": "is_input"},
    ])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == {"p_c"}
    assert {d["key"] for d in review.dropped} == {"system_size"}


def test_all_dropped_yields_empty_kept_without_llm_call():
    paper = _paper("nothing numeric grounded here")
    recipe = _recipe([_claim("a", 1.0, ""), _claim("b", 2.0, "absent quote")])
    llm = FakeClient([])  # must not be called when no survivor reaches the LLM
    review = verify_claims(paper, recipe, llm)
    assert review.kept == []
    assert len(review.dropped) == 2
    assert llm.calls == []


def test_missing_verdict_defaults_to_keep():
    paper = _paper("p_c = 0.5 and s = 1.5")
    recipe = _recipe([_claim("p_c", 0.5, "p_c = 0.5"), _claim("s", 1.5, "s = 1.5")])
    # LLM returns a verdict only for p_c; s has no verdict -> kept (benefit of the doubt)
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == {"p_c", "s"}


def test_grounds_against_source_text_not_sections():
    # source_quote present in source_text but absent from the lossy sections summary
    paper = PaperDoc(paper_id="p", sections={"results": "summary only"},
                     source_text="the exact value p_c = 0.5927 appears here")
    recipe = _recipe([_claim("p_c", 0.5927, "p_c = 0.5927")])
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == {"p_c"}


def test_apply_review_replaces_target_claims():
    recipe = _recipe([_claim("a", 1.0, "a = 1.0"), _claim("b", 2.0, "b = 2.0")])
    review = ClaimReview(kept=[recipe.target_claims[0]], dropped=[{"key": "b", "reason": "is_input"}])
    out = apply_review(recipe, review)
    assert [c.key for c in out.target_claims] == ["a"]
    assert out.governing_model == recipe.governing_model  # rest unchanged
