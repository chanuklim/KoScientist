import json
import sys

from repro.cli import main, missing_output_keys
from repro.schemas import CodeArtifact, TargetClaim, Tolerance


def _write_artifact(path):
    body = (
        "import json, os\n"
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'threshold': 0.51}))\n"
    )
    artifact = {
        "files": {"main.py": body},
        "entrypoint": f"{sys.executable} main.py",
        "env_spec": {"python": "3.11", "deps": [], "gpu": False},
        "output_keys": ["threshold"],
    }
    path.write_text(json.dumps(artifact))


def _write_recipe(path):
    recipe = {
        "target_claims": [
            {"key": "threshold", "value": 0.5, "units": "", "tolerance": {"type": "rel", "value": 0.05}, "source": "Fig 2"}
        ]
    }
    path.write_text(json.dumps(recipe))


def test_verify_reproduced_returns_zero(tmp_path, capsys):
    art = tmp_path / "artifact.json"
    rec = tmp_path / "recipe.json"
    _write_artifact(art)
    _write_recipe(rec)
    rc = main([
        "verify", "--artifact", str(art), "--recipe", str(rec),
        "--run-id", "r1", "--runs-dir", str(tmp_path / "runs"),
    ])
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "reproduced"
    assert rc == 0
    assert (tmp_path / "runs" / "r1" / "verdict.json").exists()
    assert (tmp_path / "runs" / "r1" / "execution_result.json").exists()


def test_verify_failed_returns_nonzero(tmp_path, capsys):
    art = tmp_path / "artifact.json"
    rec = tmp_path / "recipe.json"
    _write_artifact(art)
    rec.write_text(json.dumps({"target_claims": [
        {"key": "threshold", "value": 0.9, "tolerance": {"type": "rel", "value": 0.05}}
    ]}))
    rc = main([
        "verify", "--artifact", str(art), "--recipe", str(rec),
        "--run-id", "r2", "--runs-dir", str(tmp_path / "runs"),
    ])
    assert rc == 1
    # artifacts are persisted even on a failed reproduction
    assert (tmp_path / "runs" / "r2" / "verdict.json").exists()
    assert (tmp_path / "runs" / "r2" / "execution_result.json").exists()


def test_verify_missing_input_returns_exit_2(tmp_path, capsys):
    rc = main([
        "verify", "--artifact", str(tmp_path / "nope.json"),
        "--recipe", str(tmp_path / "nope_recipe.json"),
        "--run-id", "r3", "--runs-dir", str(tmp_path / "runs"),
    ])
    assert rc == 2
    assert "input file not found" in capsys.readouterr().err


def test_verify_invalid_schema_returns_exit_2(tmp_path, capsys):
    art = tmp_path / "artifact.json"
    rec = tmp_path / "recipe.json"
    art.write_text(json.dumps({"entrypoint": "x"}))  # missing required 'files'
    _write_recipe(rec)
    rc = main([
        "verify", "--artifact", str(art), "--recipe", str(rec),
        "--run-id", "r4", "--runs-dir", str(tmp_path / "runs"),
    ])
    assert rc == 2
    assert "invalid input" in capsys.readouterr().err


def _claim(key):
    return TargetClaim(key=key, value=1.0, tolerance=Tolerance(type="abs", value=0.1))


def test_missing_output_keys_detects_uncovered_claims():
    art = CodeArtifact(files={"main.py": ""}, entrypoint="x", output_keys=["a"])
    assert missing_output_keys(art, [_claim("a")]) == []
    assert missing_output_keys(art, [_claim("a"), _claim("b")]) == ["b"]


def test_verify_uncovered_claim_returns_exit_2(tmp_path, capsys):
    art = tmp_path / "artifact.json"
    rec = tmp_path / "recipe.json"
    _write_artifact(art)  # output_keys == ["threshold"]
    rec.write_text(json.dumps({"target_claims": [
        {"key": "threshold", "value": 0.5, "tolerance": {"type": "rel", "value": 0.05}},
        {"key": "energy", "value": 1.0, "tolerance": {"type": "abs", "value": 0.1}},
    ]}))
    rc = main([
        "verify", "--artifact", str(art), "--recipe", str(rec),
        "--run-id", "r6", "--runs-dir", str(tmp_path / "runs"),
    ])
    assert rc == 2
    err = capsys.readouterr().err
    assert "missing target claim keys" in err
    assert "energy" in err


def test_verify_recipe_missing_target_claims_returns_exit_2(tmp_path, capsys):
    art = tmp_path / "artifact.json"
    rec = tmp_path / "recipe.json"
    _write_artifact(art)
    rec.write_text(json.dumps({"wrong_key": []}))  # missing 'target_claims'
    rc = main([
        "verify", "--artifact", str(art), "--recipe", str(rec),
        "--run-id", "r5", "--runs-dir", str(tmp_path / "runs"),
    ])
    assert rc == 2
    assert "invalid input" in capsys.readouterr().err
