from repro.critic import find_collapsed_outputs, find_echoed_outputs
from repro.schemas import CodeArtifact


def _art(files):
    return CodeArtifact(files=files, entrypoint="python main.py")


# --- echoes in answer-bearing positions (flagged) ---

def test_flags_literal_in_output_dict():
    art = _art({"main.py": "import json, os\njson.dump({'qc': 0.162391}, open(os.environ['REPRO_RESULTS_PATH'], 'w'))\n"})
    assert find_echoed_outputs(art, {"qc": 0.162391}) == ["qc"]


def test_flags_assignment_to_key_named_variable():
    src = "qc = float(16)\nimport json, os\njson.dump({'qc': qc}, open(os.environ['REPRO_RESULTS_PATH'], 'w'))\n"
    assert find_echoed_outputs(_art({"main.py": src}), {"qc": 16.0}) == ["qc"]


def test_flags_one_hop_variable_into_output_dict():
    src = "ans = 0.59328456\nimport json, os\njson.dump({'pc': ans}, open(os.environ['REPRO_RESULTS_PATH'], 'w'))\n"
    assert find_echoed_outputs(_art({"main.py": src}), {"pc": 0.59328456}) == ["pc"]


def test_flags_subscript_assignment():
    src = "r = {}\nr['x'] = -3.5\n"
    assert find_echoed_outputs(_art({"main.py": src}), {"x": -3.5}) == ["x"]


def test_flags_function_return_literal_wired_to_key():
    # the common 2-hop hardcode: a helper returns the constant, the output dict
    # calls it under the claim key
    src = (
        "def pc():\n"
        "    return 0.59328456\n"
        "out = {'pc': pc()}\n"
    )
    assert find_echoed_outputs(_art({"main.py": src}), {"pc": 0.59328456}) == ["pc"]


def test_flags_function_return_via_variable():
    src = (
        "def pc():\n"
        "    return 0.59328456\n"
        "ans = pc()\n"
        "out = {'pc': ans}\n"
    )
    assert find_echoed_outputs(_art({"main.py": src}), {"pc": 0.59328456}) == ["pc"]


def test_does_not_flag_function_returning_computed_value():
    src = (
        "def pc():\n"
        "    return solve(3)\n"
        "out = {'pc': pc()}\n"
    )
    assert find_echoed_outputs(_art({"main.py": src}), {"pc": 0.59}) == []


def test_flags_negative_literal_in_output_dict():
    art = _art({"main.py": "import json\nout = {'energy': -3.5}\n"})
    assert find_echoed_outputs(art, {"energy": -3.5}) == ["energy"]


# --- computed values and structural literals (NOT flagged) ---

def test_does_not_flag_computed_value():
    src = "qc = 0.1 + 0.0623\nout = {'qc': qc}\n"  # 0.1623 is never a literal
    assert find_echoed_outputs(_art({"main.py": src}), {"qc": 0.1623}) == []


def test_does_not_flag_structural_literal_matching_value():
    # produced value 1.0 coincides with ubiquitous structural literals (-1, 1/n,
    # loop bounds) but none is tied to the output key -> not an echo.
    src = (
        "parent = [-1] * n\n"
        "for v in range(1, n):\n"
        "    if parent[v] == -1:\n"
        "        k = 1 / n\n"
        "out = {'mean_degree': compute()}\n"
    )
    assert find_echoed_outputs(_art({"main.py": src}), {"mean_degree": 1.0}) == []


def test_does_not_flag_value_only_in_comment_or_formula():
    src = "# the paper states the threshold at <k> = 1.706\nout = {'kc': solve()}\n"
    assert find_echoed_outputs(_art({"main.py": src}), {"kc": 1.706}) == []


def test_zero_result_is_not_flagged():
    src = "total = 0.0\nout = {'net_flux': 0.0}\n"
    assert find_echoed_outputs(_art({"main.py": src}), {"net_flux": 0.0}) == []


# --- non-python / unparseable fall back to conservative literal scan ---

def test_non_python_files_scanned_by_regex():
    # an exact answer smuggled into a data file is still suspicious
    art = _art({"main.py": "pass\n", "data.txt": "precomputed answer: 0.777"})
    assert find_echoed_outputs(art, {"x": 0.777}) == ["x"]


def test_unparseable_python_falls_back_to_regex():
    art = _art({"main.py": "def broken(:\n    out = {'x': 0.991}\n"})
    assert find_echoed_outputs(art, {"x": 0.991}) == ["x"]


# --- anti-collapse critic ---

def test_collapse_flags_distinct_keys_sharing_value():
    assert find_collapsed_outputs({"a": 0.5, "b": 0.5, "c": 0.7}) == ["a", "b"]


def test_collapse_exempts_zero():
    assert find_collapsed_outputs({"a": 0.0, "b": 0.0}) == []


def test_collapse_ignores_nonfinite():
    assert find_collapsed_outputs({"a": float("nan"), "b": float("nan")}) == []


def test_collapse_none_when_all_distinct():
    assert find_collapsed_outputs({"a": 1.0, "b": 2.0, "c": 3.0}) == []


def test_collapse_single_key_never_flagged():
    assert find_collapsed_outputs({"a": 1.0}) == []


def test_collapse_three_way_and_multi_group():
    # three keys share one value, two others share a different value
    assert find_collapsed_outputs({"a": 0.5, "b": 0.5, "c": 0.5, "d": 2.0, "e": 2.0, "f": 9.0}) == [
        "a", "b", "c", "d", "e"
    ]


def test_collapse_excludes_bool():
    # True == 1.0 in Python; bools must not collapse against a real 1.0 value
    assert find_collapsed_outputs({"a": True, "b": 1.0}) == []


def test_collapse_uses_tolerance_not_exact_equality():
    # values within _REL_TOL (1e-9) are treated as collapsed
    assert find_collapsed_outputs({"a": 1.0, "b": 1.0 + 1e-12}) == ["a", "b"]
