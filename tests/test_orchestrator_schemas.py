from repro.schemas import Attempt, Budget, ReproduceResult


def test_budget_defaults():
    b = Budget()
    assert b.max_iterations == 5
    assert b.max_wall_time_s == 600.0


def test_attempt_roundtrip():
    a = Attempt(index=0, exec_status="ok", verdict_status="failed", score=0.0, failure_class="numeric_mismatch")
    loaded = Attempt.model_validate_json(a.model_dump_json())
    assert loaded == a
    assert loaded.repair_feedback == ""


def test_reproduce_result_defaults_and_roundtrip():
    r = ReproduceResult(status="failed")
    assert r.attempts == []
    assert r.final_verdict is None
    assert r.final_artifact is None
    assert r.iterations_used == 0
    loaded = ReproduceResult.model_validate_json(r.model_dump_json())
    assert loaded == r


def test_attempt_failure_class_is_constrained():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Attempt(index=0, exec_status="ok", verdict_status="failed", score=0.0, failure_class="bogus")
