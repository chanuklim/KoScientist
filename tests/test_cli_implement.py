import json

from repro.cli import main
from repro.llm import FakeClient
from repro.schemas import CodeArtifact


def _recipe_json():
    return json.dumps({
        "governing_model": "m",
        "numerical_method": "n",
        "parameters": [],
        "inputs": [],
        "target_claims": [
            {"key": "threshold", "value": 0.5, "tolerance": {"type": "rel", "value": 0.05}}
        ],
        "assumptions": [],
        "confidence": {},
    })


def _impl_json():
    return json.dumps({
        "files": {"main.py": "import json, os\nopen(os.environ['REPRO_RESULTS_PATH'],'w').write('{\"threshold\": 0.5}')\n"},
        "entrypoint": "python main.py",
        "deps": [],
        "gpu": False,
    })


def test_implement_writes_artifact(tmp_path):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json())
    out = tmp_path / "artifact.json"
    rc = main(["implement", "--recipe", str(recipe), "--out", str(out)],
              llm=FakeClient([_impl_json()]))
    assert rc == 0
    art = CodeArtifact.model_validate_json(out.read_text())
    assert art.output_keys == ["threshold"]
    assert "main.py" in art.files


def test_implement_missing_recipe_returns_exit_2(tmp_path, capsys):
    rc = main(["implement", "--recipe", str(tmp_path / "nope.json"), "--out", str(tmp_path / "a.json")],
              llm=FakeClient([_impl_json()]))
    assert rc == 2
    assert "not found" in capsys.readouterr().err


def test_implement_invalid_model_output_returns_exit_2(tmp_path, capsys):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(_recipe_json())
    out = tmp_path / "artifact.json"
    rc = main(["implement", "--recipe", str(recipe), "--out", str(out)],
              llm=FakeClient(["{}", "{}"]))
    assert rc == 2
    assert "valid CodeArtifact" in capsys.readouterr().err
