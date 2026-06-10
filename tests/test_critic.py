from repro.critic import find_echoed_outputs
from repro.schemas import CodeArtifact


def _art(files):
    return CodeArtifact(files=files, entrypoint="python main.py")


def test_flags_exact_literal_echo():
    art = _art({"main.py": "v = 0.162391\nprint(v)\n"})
    assert find_echoed_outputs(art, {"qc": 0.162391}) == ["qc"]


def test_does_not_flag_computed_value():
    # 리터럴은 0.1과 0.0623뿐 — 산출값 0.1623은 계산으로만 나온다
    art = _art({"main.py": "v = 0.1 + 0.0623\n"})
    assert find_echoed_outputs(art, {"qc": 0.1623}) == []


def test_flags_negative_literal():
    art = _art({"main.py": "e = -3.5\n"})
    assert find_echoed_outputs(art, {"energy": -3.5}) == ["energy"]


def test_non_python_files_scanned_by_regex():
    art = _art({"main.py": "pass\n", "data.txt": "precomputed answer: 0.777"})
    assert find_echoed_outputs(art, {"x": 0.777}) == ["x"]


def test_unparseable_python_falls_back_to_regex():
    art = _art({"main.py": "def broken(:\n    0.991\n"})
    assert find_echoed_outputs(art, {"x": 0.991}) == ["x"]
