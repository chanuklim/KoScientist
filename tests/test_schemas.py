import json

from repro.schemas import (
    CodeArtifact,
    ExecutionResult,
    TargetClaim,
    Tolerance,
    Verdict,
    ClaimVerdict,
)


def test_target_claim_roundtrip():
    claim = TargetClaim(
        key="critical_threshold",
        value=0.5,
        units="",
        tolerance=Tolerance(type="rel", value=0.05),
        source="Fig 2",
    )
    dumped = claim.model_dump_json()
    loaded = TargetClaim.model_validate_json(dumped)
    assert loaded == claim


def test_code_artifact_defaults():
    art = CodeArtifact(files={"main.py": "print('hi')"}, entrypoint="python main.py")
    assert art.env_spec.gpu is False
    assert art.output_keys == []


def test_execution_result_defaults():
    res = ExecutionResult(status="ok")
    assert res.produced == {}
    assert res.logs.stdout == ""


def test_verdict_serializes_nested_claims():
    v = Verdict(
        per_claim=[ClaimVerdict(key="k", target=1.0, produced=1.0, passed=True, error_margin=0.0)],
        score=1.0,
        status="reproduced",
        report="1/1",
    )
    assert json.loads(v.model_dump_json())["per_claim"][0]["passed"] is True


def test_target_claim_importance_defaults_primary():
    from repro.schemas import TargetClaim, Tolerance
    c = TargetClaim(key="a", value=1.0, tolerance=Tolerance(type="abs", value=0.1))
    assert c.importance == "primary"
    c2 = TargetClaim(key="b", value=1.0, tolerance=Tolerance(type="abs", value=0.1), importance="secondary")
    assert c2.importance == "secondary"


def test_claim_verdict_has_weight_and_echoed():
    from repro.schemas import ClaimVerdict
    cv = ClaimVerdict(key="a", target=1.0, produced=1.0, passed=True, error_margin=0.0)
    assert cv.weight == 1.0 and cv.echoed is False


def test_verdict_accepts_mostly_reproduced():
    from repro.schemas import Verdict
    v = Verdict(per_claim=[], score=0.85, status="mostly_reproduced")
    assert v.status == "mostly_reproduced"


def test_reproduce_result_accepts_mostly_reproduced():
    from repro.schemas import ReproduceResult
    r = ReproduceResult(status="mostly_reproduced")
    assert r.status == "mostly_reproduced"


def test_parameter_stated_defaults_true():
    from repro.schemas import Parameter
    p = Parameter(name="alpha", value="1.0")
    assert p.stated is True
    p2 = Parameter(name="beta", value="not given in paper", stated=False)
    assert p2.stated is False


def test_target_claim_source_quote_defaults_empty():
    from repro.schemas import TargetClaim, Tolerance
    c = TargetClaim(key="a", value=1.0, tolerance=Tolerance(type="abs", value=0.1))
    assert c.source_quote == ""
    c2 = TargetClaim(key="b", value=1.0, tolerance=Tolerance(type="abs", value=0.1),
                     source_quote="the critical point p_c = 0.59")
    assert "0.59" in c2.source_quote


def test_parameter_free_defaults_false():
    from repro.schemas import Parameter
    p = Parameter(name="k", value="3.0")
    assert p.free is False
    p2 = Parameter(name="N", value="system size", stated=False, free=True)
    assert p2.free is True and p2.stated is False


def test_parameter_free_coerced_false_when_stated():
    from repro.schemas import Parameter
    p = Parameter(name="k", value="3.0", stated=True, free=True)
    assert p.free is False  # free is meaningless for a stated value; coerced off


def test_targetclaim_coerces_structured_strings():
    # gpt-mini sometimes returns conditions/definition/source_quote as dict/list/number
    # instead of a string; coerce rather than reject the whole recipe.
    from repro.schemas import TargetClaim, Tolerance
    c = TargetClaim(
        key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01),
        conditions={"kappa": 2.1, "r": 0.15}, definition=["mean", "degree"], source_quote=42,
    )
    assert isinstance(c.conditions, str) and "kappa" in c.conditions
    assert isinstance(c.definition, str) and "mean" in c.definition
    assert c.source_quote == "42"


def test_parameter_coerces_numeric_value():
    from repro.schemas import Parameter
    assert Parameter(name="N", value=5).value == "5"
    assert Parameter(name="alpha", value=1.0).value == "1.0"
    assert Parameter(name="dist", value=["a", "b"]).value == '["a", "b"]'
