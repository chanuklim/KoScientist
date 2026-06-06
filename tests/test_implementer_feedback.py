import json

from repro.implementer import implement_recipe
from repro.llm import FakeClient
from repro.schemas import ReproductionRecipe, TargetClaim, Tolerance


def _recipe():
    return ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="rel", value=0.05))],
    )


def _impl_json():
    return json.dumps({"files": {"main.py": "pass"}, "entrypoint": "python main.py", "deps": [], "gpu": False})


def test_feedback_none_omits_feedback_section():
    fake = FakeClient([_impl_json()])
    implement_recipe(_recipe(), fake)  # no feedback
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "PREVIOUS ATTEMPT FEEDBACK" not in blob


def test_feedback_is_appended_when_provided():
    fake = FakeClient([_impl_json()])
    implement_recipe(_recipe(), fake, feedback="it printed 2.0 but target is 1.0")
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "PREVIOUS ATTEMPT FEEDBACK" in blob
    assert "it printed 2.0 but target is 1.0" in blob
