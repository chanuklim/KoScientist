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
