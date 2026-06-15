import json
import sys

from repro.cli import main
from repro.llm import FakeClient
from repro.schemas import ReproduceResult

PLAN = json.dumps({"approach": "a", "steps": ["s"], "pitfalls": ["p"]})


def _recipe_json(with_claim=True):
    claims = [{"key": "x", "value": 1.0, "tolerance": {"type": "abs", "value": 0.01}}] if with_claim else []
    return json.dumps({
        "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
        "target_claims": claims, "assumptions": [], "confidence": {},
    })


def _impl(value):
    half = value / 2
    body = (
        "import json, os\n"
        f"v = {half!r} + {half!r}\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': v}))\n"
    )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})


def test_reproduce_success_returns_zero_and_saves_result(tmp_path):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json())
    rc = main(
        ["reproduce", "--recipe", str(recipe), "--run-id", "r1", "--runs-dir", str(tmp_path / "runs")],
        llm=FakeClient([PLAN, _impl(2.0), _impl(1.0)]),  # plan + repair then succeed
    )
    assert rc == 0
    saved = ReproduceResult.model_validate_json((tmp_path / "runs" / "r1" / "reproduce_result.json").read_text())
    assert saved.status == "reproduced"
    assert (tmp_path / "runs" / "r1" / "final_artifact.json").exists()


def test_reproduce_failure_returns_one(tmp_path):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json())
    rc = main(
        ["reproduce", "--recipe", str(recipe), "--run-id", "r2", "--runs-dir", str(tmp_path / "runs"),
         "--max-iterations", "2"],
        llm=FakeClient([PLAN, _impl(9.0), _impl(9.0)]),  # plan + always wrong
    )
    assert rc == 1


def test_reproduce_empty_target_claims_returns_exit_2(tmp_path, capsys):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json(with_claim=False))
    rc = main(
        ["reproduce", "--recipe", str(recipe), "--run-id", "r3", "--runs-dir", str(tmp_path / "runs")],
        llm=FakeClient([_impl(1.0)]),
    )
    assert rc == 2
    assert "no target_claims" in capsys.readouterr().err


def test_reproduce_missing_recipe_returns_exit_2(tmp_path, capsys):
    rc = main(
        ["reproduce", "--recipe", str(tmp_path / "nope.json"), "--run-id", "r4", "--runs-dir", str(tmp_path / "runs")],
        llm=FakeClient([_impl(1.0)]),
    )
    assert rc == 2
    assert "not found" in capsys.readouterr().err
