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


def test_only_empty_quote_is_hard_dropped_ungrounded_goes_to_llm():
    paper = _paper("the threshold is 0.5927 here")
    recipe = _recipe([
        _claim("a", 0.5927, "threshold is 0.5927"),       # grounded -> LLM
        _claim("b", 1.0, ""),                              # empty quote -> hard drop
        _claim("c", 2.0, "value is 2.0 somewhere else"),  # quote not found -> still LLM (soft)
    ])
    # LLM sees survivors a AND c (b hard-dropped); it keeps a, drops c on the merits
    llm = FakeClient([_verify_response([
        {"key": "a", "keep": True, "reason": ""},
        {"key": "c", "keep": False, "reason": "value_mismatch"},
    ])])
    review = verify_claims(paper, recipe, llm)
    kept = {c.key for c in review.kept}
    dropped = {d["key"]: d["reason"] for d in review.dropped}
    assert kept == {"a"}
    assert dropped["b"] == "no_source_quote"
    assert dropped["c"] == "value_mismatch"  # LLM decided, not the prefilter


def test_ungrounded_quote_can_be_kept_by_llm():
    # the recovery behavior: a paraphrased (not verbatim) quote is not auto-dropped
    paper = _paper("we obtain a percolation threshold of about 0.593 for the lattice")
    recipe = _recipe([_claim("p_c", 0.593, "percolation threshold p_c = 0.593")])  # paraphrase, not verbatim
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == {"p_c"}
    # the LLM call payload carried quote_found=False for this claim
    _, parts = llm.calls[0]
    assert '"quote_found": false' in parts[0]["text"]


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


def test_all_empty_quotes_yield_empty_kept_without_llm_call():
    paper = _paper("nothing grounded here")
    recipe = _recipe([_claim("a", 1.0, ""), _claim("b", 2.0, "")])  # both empty -> hard drop, no survivor
    llm = FakeClient([])  # must not be called when no survivor reaches the LLM
    review = verify_claims(paper, recipe, llm)
    assert review.kept == []
    assert {d["reason"] for d in review.dropped} == {"no_source_quote"}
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


# --- restates_param hint ---

from repro.schemas import Parameter


def test_restates_param_hint_in_prompt():
    paper = _paper("the mean degree is set to 2.5; the threshold p_c = 0.59 follows")
    recipe = _recipe([_claim("p_c", 0.59, "p_c = 0.59"), _claim("mean_degree", 2.5, "mean degree is set to 2.5")])
    recipe = recipe.model_copy(update={"parameters": [Parameter(name="k_mean", value="2.5")]})
    llm = FakeClient([_verify_response([
        {"key": "p_c", "keep": True, "reason": ""},
        {"key": "mean_degree", "keep": False, "reason": "is_input"},
    ])])
    review = verify_claims(paper, recipe, llm)
    _, parts = llm.calls[0]
    blob = " ".join(p["text"] for p in parts if p["type"] == "text")
    assert '"restates_param": "k_mean"' in blob   # mean_degree(2.5) flagged as matching param k_mean
    assert {c.key for c in review.kept} == {"p_c"}
    assert {d["key"] for d in review.dropped} == {"mean_degree"}


def test_restates_param_empty_when_no_match():
    paper = _paper("p_c = 0.59 is the computed threshold")
    recipe = _recipe([_claim("p_c", 0.59, "p_c = 0.59")])
    recipe = recipe.model_copy(update={"parameters": [Parameter(name="size", value="1000")]})
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    _, parts = llm.calls[0]
    blob = " ".join(p["text"] for p in parts if p["type"] == "text")
    assert '"restates_param": ""' in blob
    assert {c.key for c in review.kept} == {"p_c"}


def test_descriptive_fact_claim_dropped():
    # a cited-study dataset size is a descriptive fact, not a reproducible result
    paper = _paper("Klovdahl (1985) studied a contact network of 40 individuals.")
    recipe = _recipe([_claim("cited_network_size", 40.0, "network of 40 individuals")])
    llm = FakeClient([_verify_response([
        {"key": "cited_network_size", "keep": False, "reason": "descriptive_fact"},
    ])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == set()
    assert review.dropped[0]["reason"] == "descriptive_fact"


def test_computed_result_claim_kept_alongside_descriptive_axis():
    paper = _paper("We compute the percolation threshold p_c = 0.59 for this lattice.")
    recipe = _recipe([_claim("p_c", 0.59, "percolation threshold p_c = 0.59")])
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == {"p_c"}


def test_descriptive_fact_instruction_in_prompt():
    paper = _paper("p_c = 0.59 is the computed threshold")
    recipe = _recipe([_claim("p_c", 0.59, "p_c = 0.59")])
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    verify_claims(paper, recipe, llm)
    system, _ = llm.calls[0]
    assert "descriptive_fact" in system


def test_param_matching_result_kept_when_llm_keeps():
    # duplication/coincidence: claim value equals a param but the LLM judges it a result -> keep
    paper = _paper("the dynamic exponent z = 6.25 is measured from the MSD")
    recipe = _recipe([_claim("dynamic_exponent", 6.25, "dynamic exponent z = 6.25")])
    recipe = recipe.model_copy(update={"parameters": [Parameter(name="z_param", value="6.25")]})
    llm = FakeClient([_verify_response([{"key": "dynamic_exponent", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    assert {c.key for c in review.kept} == {"dynamic_exponent"}  # not auto-dropped despite param match


# --- requires_external_dataset (e) ---

def test_external_dataset_criterion_in_prompt():
    from repro.claim_critic import VERIFY_SYSTEM
    assert "requires_external_dataset" in VERIFY_SYSTEM
    assert "synthetic" in VERIFY_SYSTEM  # conservative guard: keep synthetic/closed-form claims


def test_external_dataset_claim_dropped():
    paper = _paper("On the real Internet router-level map (6209 nodes) the attack threshold is 0.03.")
    recipe = _recipe([_claim("internet_attack_threshold", 0.03, "attack threshold is 0.03")])
    llm = FakeClient([_verify_response([
        {"key": "internet_attack_threshold", "keep": False, "reason": "requires_external_dataset"},
    ])])
    review = verify_claims(paper, recipe, llm)
    assert review.kept == []
    assert review.dropped[0]["reason"] == "requires_external_dataset"


def test_synthetic_model_claim_kept_despite_real_validation():
    # ER threshold is computable from a synthetic network; keep it even though the
    # paper also confirmed it on a real map. (conservative-guard regression pin)
    paper = _paper("The ER percolation threshold p_c = 0.25, also confirmed on a real router map.")
    recipe = _recipe([_claim("er_pc", 0.25, "percolation threshold p_c = 0.25")])
    llm = FakeClient([_verify_response([{"key": "er_pc", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    assert [c.key for c in review.kept] == ["er_pc"]
    assert review.dropped == []


def test_verify_claims_uses_temperature_zero():
    paper = _paper("p_c = 0.5 computed result")
    recipe = _recipe([_claim("p_c", 0.5, "p_c = 0.5")])
    llm = FakeClient([_verify_response([{"key": "p_c", "keep": True, "reason": ""}])])
    verify_claims(paper, recipe, llm)
    assert llm.temperatures == [0.0]
