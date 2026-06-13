from repro.schemas import ExecutionResult, TargetClaim, Tolerance
from repro.verifier import verify


def _claim(key, value, ttype, tol):
    return TargetClaim(key=key, value=value, tolerance=Tolerance(type=ttype, value=tol))


def test_all_pass_relative_within_tolerance():
    claims = [_claim("a", 100.0, "rel", 0.05)]
    res = ExecutionResult(status="ok", produced={"a": 103.0})  # 3% off
    v = verify(res, claims)
    assert v.status == "reproduced"
    assert v.score == 1.0
    assert v.per_claim[0].passed is True


def test_relative_outside_tolerance_fails():
    claims = [_claim("a", 100.0, "rel", 0.05)]
    res = ExecutionResult(status="ok", produced={"a": 110.0})  # 10% off
    v = verify(res, claims)
    assert v.status == "failed"
    assert v.per_claim[0].passed is False
    assert abs(v.per_claim[0].error_margin - 0.10) < 1e-9


def test_absolute_tolerance_boundary_inclusive():
    claims = [_claim("a", 1.0, "abs", 0.1)]
    res = ExecutionResult(status="ok", produced={"a": 1.1})  # exactly on boundary
    v = verify(res, claims)
    assert v.per_claim[0].passed is True


def test_partial_when_some_pass():
    claims = [
        _claim("a", 1.0, "abs", 0.1),
        _claim("b", 2.0, "abs", 0.1),
    ]
    res = ExecutionResult(status="ok", produced={"a": 1.05, "b": 5.0})
    v = verify(res, claims)
    assert v.status == "partial"
    assert v.score == 0.5


def test_missing_key_is_failed_with_none_margin():
    claims = [_claim("a", 1.0, "abs", 0.1)]
    res = ExecutionResult(status="ok", produced={})
    v = verify(res, claims)
    assert v.per_claim[0].produced is None
    assert v.per_claim[0].error_margin is None
    assert v.per_claim[0].passed is False
    assert v.status == "failed"


def test_zero_target_relative_falls_back_to_absolute():
    # relative tolerance is undefined at target 0, so margin is computed absolutely.
    # produced 0.1 with abs margin 0.1 > tolerance 0.05 -> fails (proves no div-by-zero, abs fallback).
    claims = [_claim("a", 0.0, "rel", 0.05)]
    res = ExecutionResult(status="ok", produced={"a": 0.1})
    v = verify(res, claims)
    assert abs(v.per_claim[0].error_margin - 0.1) < 1e-9
    assert v.per_claim[0].passed is False


def test_nonzero_exec_status_is_failed():
    claims = [_claim("a", 1.0, "abs", 0.1)]
    res = ExecutionResult(status="runtime_error")
    v = verify(res, claims)
    assert v.status == "failed"
    assert v.per_claim[0].produced is None


def test_zero_tolerance_exact_match_passes():
    claims = [_claim("a", 1.0, "abs", 0.0)]
    res = ExecutionResult(status="ok", produced={"a": 1.0})
    v = verify(res, claims)
    assert v.per_claim[0].passed is True
    assert v.status == "reproduced"


def test_zero_tolerance_tiny_diff_fails():
    claims = [_claim("a", 1.0, "abs", 0.0)]
    res = ExecutionResult(status="ok", produced={"a": 1.0 + 1e-12})
    v = verify(res, claims)
    assert v.per_claim[0].passed is False
    assert v.status == "failed"


def _wclaim(key, value, ttype, tol, importance="primary"):
    return TargetClaim(key=key, value=value, tolerance=Tolerance(type=ttype, value=tol), importance=importance)


def test_weighted_score_favors_primary_claim():
    claims = [
        _wclaim("p", 1.0, "abs", 0.1, "primary"),    # weight 2.0, passes
        _wclaim("s", 2.0, "abs", 0.1, "secondary"),  # weight 1.0, fails
    ]
    res = ExecutionResult(status="ok", produced={"p": 1.0, "s": 5.0})
    v = verify(res, claims)
    assert abs(v.score - (2.0 / 3.0)) < 1e-9
    assert v.status == "partial"
    assert v.per_claim[0].weight == 2.0 and v.per_claim[1].weight == 1.0


def test_mostly_reproduced_tier():
    claims = [_wclaim(f"c{i}", 1.0, "abs", 0.1) for i in range(5)]
    produced = {f"c{i}": 1.0 for i in range(4)}
    produced["c4"] = 99.0
    v = verify(ExecutionResult(status="ok", produced=produced), claims)
    assert abs(v.score - 0.8) < 1e-9
    assert v.status == "mostly_reproduced"


def test_full_pass_is_reproduced_not_mostly():
    claims = [_wclaim("a", 1.0, "abs", 0.1)]
    v = verify(ExecutionResult(status="ok", produced={"a": 1.0}), claims)
    assert v.status == "reproduced" and v.score == 1.0


def test_echoed_claim_is_failed_and_excluded_from_score():
    claims = [
        _wclaim("a", 1.0, "abs", 0.1),
        _wclaim("b", 2.0, "abs", 0.1),
    ]
    res = ExecutionResult(status="ok", produced={"a": 1.0, "b": 2.0})  # both within tolerance
    v = verify(res, claims, echoed_keys={"a"})
    a = next(p for p in v.per_claim if p.key == "a")
    assert a.passed is False and a.echoed is True
    assert a.error_margin is not None
    assert v.score == 0.5 and v.status == "partial"


def test_all_echoed_is_failed():
    claims = [_wclaim("a", 1.0, "abs", 0.1)]
    res = ExecutionResult(status="ok", produced={"a": 1.0})
    v = verify(res, claims, echoed_keys={"a"})
    assert v.status == "failed" and v.score == 0.0


def test_failed_execution_never_yields_mostly_or_partial():
    # Even if a future ExecutionResult carried produced values on a non-ok status,
    # a failed execution must never be scored as mostly_reproduced/partial.
    claims = [_wclaim(f"c{i}", 1.0, "abs", 0.1) for i in range(5)]
    produced = {f"c{i}": 1.0 for i in range(4)}  # would be score 0.8 if counted
    res = ExecutionResult(status="runtime_error", produced=produced)
    v = verify(res, claims)
    assert v.status == "failed" and v.score == 0.0
