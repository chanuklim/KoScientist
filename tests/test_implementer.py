import json
import sys

from repro.executor import LocalSubprocessExecutor
from repro.implementer import ImplementerOutput, implement_recipe
from repro.llm import FakeClient
from repro.schemas import CodeArtifact, ReproductionRecipe, TargetClaim, Tolerance
from repro.verifier import verify


def _recipe(keys_values):
    claims = [
        TargetClaim(key=k, value=v, tolerance=Tolerance(type="rel", value=0.05))
        for k, v in keys_values
    ]
    return ReproductionRecipe(governing_model="m", numerical_method="n", target_claims=claims)


def test_implementer_output_schema_defaults():
    out = ImplementerOutput(files={"main.py": "pass"}, entrypoint="python main.py")
    assert out.deps == []
    assert out.gpu is False


def test_implement_enforces_output_keys_from_claims():
    recipe = _recipe([("a", 1.0), ("b", 2.0)])
    model_json = json.dumps({"files": {"main.py": "pass"}, "entrypoint": "python main.py", "deps": ["numpy"], "gpu": False})
    art = implement_recipe(recipe, FakeClient([model_json]))
    assert isinstance(art, CodeArtifact)
    assert art.output_keys == ["a", "b"]
    assert art.entrypoint == "python main.py"
    assert art.env_spec.deps == ["numpy"]


def test_implement_prompt_names_keys_and_output_contract():
    recipe = _recipe([("energy", 42.0)])
    fake = FakeClient([json.dumps({"files": {"main.py": "x"}, "entrypoint": "python main.py"})])
    implement_recipe(recipe, fake)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    # the key must appear in the INSTRUCTION text (before the recipe JSON), proving
    # __KEYS__ substitution worked — not merely somewhere in the appended recipe.
    instructions = blob.split("RECIPE JSON:")[0]
    assert "energy" in instructions
    assert "REPRO_RESULTS_PATH" in instructions
    assert "__KEYS__" not in instructions  # placeholder was substituted


def test_implement_injects_plan_without_leaking_values():
    import json
    from repro.implementer import implement_recipe
    from repro.planner import ImplementationPlan
    from repro.llm import FakeClient
    from repro.schemas import ReproductionRecipe, TargetClaim, Tolerance

    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[TargetClaim(key="qc", value=0.7317,
                                   tolerance=Tolerance(type="abs", value=0.01), source="Fig 2")],
    )
    plan = ImplementationPlan(approach="PLAN_APPROACH_MARKER",
                              steps=["STEP_MARKER"], pitfalls=["PITFALL_MARKER"])
    impl = json.dumps({"files": {"main.py": "pass"}, "entrypoint": "python main.py", "deps": [], "gpu": False})
    fake = FakeClient([impl])
    implement_recipe(recipe, fake, plan=plan)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "PLAN_APPROACH_MARKER" in blob and "STEP_MARKER" in blob and "PITFALL_MARKER" in blob
    assert "0.7317" not in blob  # plan injection must not reintroduce the target value


def test_implement_prompt_notes_free_parameters():
    from repro.implementer import IMPLEMENT_INSTRUCTIONS
    assert "free" in IMPLEMENT_INSTRUCTIONS


def test_implement_instructions_state_300s_and_determinism():
    from repro.implementer import IMPLEMENT_INSTRUCTIONS
    assert "300 seconds" in IMPLEMENT_INSTRUCTIONS
    assert "90 seconds" not in IMPLEMENT_INSTRUCTIONS  # old limit removed
    assert "Monte" in IMPLEMENT_INSTRUCTIONS           # deterministic-vs-stochastic steering present


def test_implement_instructions_self_consistency_and_anti_default():
    from repro.implementer import IMPLEMENT_INSTRUCTIONS
    assert "physically sensible" in IMPLEMENT_INSTRUCTIONS
    assert "[0, 1]" in IMPLEMENT_INSTRUCTIONS
    assert "textbook-default" in IMPLEMENT_INSTRUCTIONS


def test_implemented_artifact_runs_and_verifies(tmp_path):
    recipe = _recipe([("threshold", 0.5)])
    program = (
        "import json, os\n"
        "with open(os.environ['REPRO_RESULTS_PATH'], 'w') as f:\n"
        "    json.dump({'threshold': 0.5}, f)\n"
    )
    model_json = json.dumps({
        "files": {"main.py": program},
        "entrypoint": f"{sys.executable} main.py",
        "deps": [],
        "gpu": False,
    })
    art = implement_recipe(recipe, FakeClient([model_json]))
    result = LocalSubprocessExecutor().run(art, tmp_path)
    verdict = verify(result, recipe.target_claims)
    assert verdict.status == "reproduced"


def test_implement_recipe_default_temperature_is_none(monkeypatch):
    monkeypatch.delenv("REPRO_IMPLEMENTER_TEMP", raising=False)
    recipe = _recipe([("qc", 0.7)])
    fake = FakeClient([json.dumps({"files": {"main.py": "x"}, "entrypoint": "python main.py"})])
    implement_recipe(recipe, fake)
    assert fake.temperatures == [None]


def test_implement_recipe_reads_temperature_env(monkeypatch):
    monkeypatch.setenv("REPRO_IMPLEMENTER_TEMP", "0.4")
    recipe = _recipe([("qc", 0.7)])
    fake = FakeClient([json.dumps({"files": {"main.py": "x"}, "entrypoint": "python main.py"})])
    implement_recipe(recipe, fake)
    assert fake.temperatures == [0.4]
