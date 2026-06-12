import json

from repro.cli import main
from repro.recipe_gate import GateResult


def _recipe(target_claims):
    return {
        "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
        "target_claims": target_claims, "assumptions": [], "confidence": {},
    }


def _claim(value=0.5, ttype="abs", tval=0.01):
    return {"key": "qc", "value": value, "tolerance": {"type": ttype, "value": tval}}


def test_gate_passing_recipe_exits_zero(tmp_path, capsys):
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(_recipe([_claim()])))
    rc = main(["gate", "--recipe", str(path)])
    assert rc == 0
    result = GateResult.model_validate_json(capsys.readouterr().out)
    assert result.passed


def test_gate_failing_recipe_exits_one_with_reasons(tmp_path, capsys):
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(_recipe([])))
    rc = main(["gate", "--recipe", str(path)])
    assert rc == 1
    result = GateResult.model_validate_json(capsys.readouterr().out)
    assert "no_target_claims" in result.reasons


def test_gate_missing_file_exits_two(tmp_path, capsys):
    rc = main(["gate", "--recipe", str(tmp_path / "absent.json")])
    assert rc == 2
    assert "not found" in capsys.readouterr().err


def test_gate_invalid_recipe_exits_two(tmp_path, capsys):
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps({"governing_model": "m"}))  # missing numerical_method
    rc = main(["gate", "--recipe", str(path)])
    assert rc == 2
    assert "invalid recipe" in capsys.readouterr().err
