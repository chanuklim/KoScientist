from repro.recipe_gate import gate_recipe
from repro.schemas import Parameter, ReproductionRecipe, TargetClaim, Tolerance


def _claim(key="qc", value=0.7, ttype="abs", tval=0.01):
    return TargetClaim(key=key, value=value, tolerance=Tolerance(type=ttype, value=tval))


def _recipe(**kwargs):
    base = dict(governing_model="m", numerical_method="n", target_claims=[_claim()])
    base.update(kwargs)
    return ReproductionRecipe(**base)


def test_good_recipe_passes():
    r = _recipe(
        parameters=[Parameter(name="p", value="3.0")],
        confidence={"target_claims": "high", "parameters": "med"},
    )
    result = gate_recipe(r)
    assert result.passed and result.reasons == []


def test_no_target_claims_fails():
    result = gate_recipe(_recipe(target_claims=[]))
    assert not result.passed
    assert "no_target_claims" in result.reasons


def test_all_low_confidence_fails():
    result = gate_recipe(_recipe(confidence={"governing_model": "low", "target_claims": "low"}))
    assert not result.passed
    assert "all_low_confidence" in result.reasons


def test_low_confidence_on_target_claims_alone_fails():
    result = gate_recipe(_recipe(confidence={"governing_model": "high", "target_claims": "low"}))
    assert not result.passed
    assert "all_low_confidence" in result.reasons


def test_mixed_confidence_passes():
    result = gate_recipe(_recipe(confidence={"governing_model": "low", "target_claims": "med"}))
    assert result.passed


def test_empty_confidence_passes():
    assert gate_recipe(_recipe(confidence={})).passed


def test_wide_relative_tolerance_fails():
    result = gate_recipe(_recipe(target_claims=[_claim(ttype="rel", tval=0.6)]))
    assert not result.passed
    assert "suspicious_tolerance" in result.reasons


def test_nonpositive_tolerance_fails():
    result = gate_recipe(_recipe(target_claims=[_claim(tval=0.0)]))
    assert not result.passed
    assert "suspicious_tolerance" in result.reasons


def test_relative_tolerance_on_zero_target_fails():
    result = gate_recipe(_recipe(target_claims=[_claim(value=0.0, ttype="rel", tval=0.05)]))
    assert not result.passed
    assert "suspicious_tolerance" in result.reasons


def test_reasonable_tolerances_pass():
    r = _recipe(target_claims=[_claim(ttype="rel", tval=0.05), _claim(key="s", ttype="abs", tval=0.001)])
    assert gate_recipe(r).passed


def test_claim_echoing_parameter_fails():
    r = _recipe(
        target_claims=[_claim(value=2.5)],
        parameters=[Parameter(name="mean_degree", value="2.5")],
    )
    result = gate_recipe(r)
    assert not result.passed
    assert "claim_echoes_parameter" in result.reasons


def test_claim_near_but_not_equal_parameter_passes():
    r = _recipe(
        target_claims=[_claim(value=2.5001)],
        parameters=[Parameter(name="mean_degree", value="2.5")],
    )
    assert gate_recipe(r).passed


def test_zero_claim_does_not_echo_zero_parameter():
    # 0 is ubiquitous as an input value; matching it proves nothing (cf. echo critic)
    r = _recipe(
        target_claims=[_claim(value=0.0)],
        parameters=[Parameter(name="offset", value="0")],
    )
    assert gate_recipe(r).passed


def test_non_numeric_parameter_is_ignored():
    r = _recipe(parameters=[Parameter(name="dist", value="exponential")])
    assert gate_recipe(r).passed


def test_nonfinite_claim_fails():
    result = gate_recipe(_recipe(target_claims=[_claim(value=float("nan"))]))
    assert not result.passed
    assert "nonfinite_claim" in result.reasons
    result = gate_recipe(_recipe(target_claims=[_claim(tval=float("inf"))]))
    assert "nonfinite_claim" in result.reasons


def test_multiple_reasons_accumulate():
    r = _recipe(
        target_claims=[_claim(ttype="rel", tval=0.9)],
        confidence={"target_claims": "low"},
    )
    result = gate_recipe(r)
    assert set(result.reasons) >= {"suspicious_tolerance", "all_low_confidence"}
    assert all(code in result.details for code in result.reasons)


def _param(name, stated=True, free=False):
    return Parameter(name=name, value=("1.0" if stated else "not stated"), stated=stated, free=free)


def test_under_specified_absolute_threshold():
    r = _recipe(parameters=[_param("a", False), _param("b", False), _param("c", False)])
    result = gate_recipe(r)
    assert not result.passed
    assert "under_specified" in result.reasons
    assert "a" in result.details["under_specified"]


def test_under_specified_fraction_threshold():
    # 2 of 3 unstated -> >= 50% and >= 2 -> flagged
    r = _recipe(parameters=[_param("a", False), _param("b", False), _param("c", True)])
    assert "under_specified" in gate_recipe(r).reasons


def test_not_under_specified_when_mostly_stated():
    # 1 of 4 unstated -> below both thresholds
    r = _recipe(parameters=[_param("a", False), _param("b"), _param("c"), _param("d")])
    assert "under_specified" not in gate_recipe(r).reasons


def test_not_under_specified_when_all_stated():
    r = _recipe(parameters=[_param("a"), _param("b"), _param("c")])
    assert "under_specified" not in gate_recipe(r).reasons


def test_single_unstated_parameter_not_under_specified():
    r = _recipe(parameters=[_param("a", False)])
    assert "under_specified" not in gate_recipe(r).reasons


def test_under_specified_exact_half_boundary():
    # 2 of 4 unstated -> exactly 50% -> flags (>= rule); pins the boundary
    r = _recipe(parameters=[_param("a", False), _param("b", False), _param("c"), _param("d")])
    assert "under_specified" in gate_recipe(r).reasons


def test_free_unstated_params_not_counted_under_specified():
    r = _recipe(parameters=[_param("N", False, free=True), _param("reps", False, free=True),
                            _param("L", False, free=True)])
    assert "under_specified" not in gate_recipe(r).reasons


def test_required_missing_still_gated_with_free_present():
    r = _recipe(parameters=[_param("a", False), _param("b", False), _param("c", False),
                            _param("N", False, free=True)])
    res = gate_recipe(r)
    assert "under_specified" in res.reasons
    assert "a" in res.details["under_specified"] and "N" not in res.details["under_specified"]


def test_free_below_threshold_required_passes():
    r = _recipe(parameters=[_param("b", False), _param("N", False, free=True),
                            _param("c"), _param("d")])
    assert "under_specified" not in gate_recipe(r).reasons
