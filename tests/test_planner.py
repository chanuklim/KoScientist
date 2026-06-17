import json

from repro.planner import ImplementationPlan, make_plan
from repro.llm import FakeClient
from repro.schemas import ReproductionRecipe, TargetClaim, Tolerance


def _plan_json():
    return json.dumps({
        "approach": "map the generating-function model to a fixed-point iteration",
        "steps": ["build degree distribution", "iterate u = G1(u) to convergence", "compute S = 1 - G0(u)"],
        "pitfalls": ["use a tight convergence tolerance", "average over enough realizations"],
    })


def _recipe():
    return ReproductionRecipe(
        governing_model="generating functions for percolation",
        numerical_method="fixed-point iteration",
        target_claims=[TargetClaim(key="qc", value=0.7317, units="",
                                   tolerance=Tolerance(type="abs", value=0.01), source="Fig 2")],
    )


def test_make_plan_parses_implementation_plan():
    fake = FakeClient([_plan_json()])
    plan = make_plan(_recipe(), fake)
    assert isinstance(plan, ImplementationPlan)
    assert "fixed-point" in plan.approach
    assert len(plan.steps) == 3 and len(plan.pitfalls) == 2


def test_make_plan_input_is_blinded_no_target_value():
    fake = FakeClient([_plan_json()])
    make_plan(_recipe(), fake)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "qc" in blob and "Fig 2" in blob   # key/source are passed
    assert "0.7317" not in blob                # the target value is never shown to the planner


def test_make_plan_uses_temperature_zero():
    fake = FakeClient([_plan_json()])
    make_plan(_recipe(), fake)
    assert fake.temperatures == [0.0]
