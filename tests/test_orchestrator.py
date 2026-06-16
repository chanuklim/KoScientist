import json
import sys

from repro.executor import LocalSubprocessExecutor
from repro.llm import FakeClient
from repro.orchestrator import _build_repair_feedback, reproduce
from repro.schemas import Budget, CodeArtifact, ExecutionResult, ReproductionRecipe, TargetClaim, Tolerance
from repro.verifier import verify


def _recipe():
    return ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01))],
    )


def _impl(value=None, raise_it=False):
    """An ImplementerOutput JSON whose program COMPUTES {'x': value} (so the echo
    critic does not flag it) or raises."""
    if raise_it:
        body = "raise SystemExit(1)\n"
    else:
        half = value / 2
        body = (
            "import json, os\n"
            f"v = {half!r} + {half!r}\n"
            "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': v}))\n"
        )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})


class _Clock:
    def __init__(self, values):
        self.values = list(values)
        self.i = 0

    def __call__(self):
        v = self.values[min(self.i, len(self.values) - 1)]
        self.i += 1
        return v


def test_reproduce_succeeds_first_try(tmp_path):
    llm = FakeClient([_plan_json(), _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.iterations_used == 1
    assert len(res.attempts) == 1
    assert res.attempts[0].failure_class == "none"
    assert res.stop_reason == "reproduced"
    assert res.final_artifact is not None


def test_reproduce_repairs_numeric_mismatch_then_succeeds(tmp_path):
    llm = FakeClient([_plan_json(), _impl(value=2.0), _impl(value=1.0)])  # wrong, then right
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.iterations_used == 2
    assert res.attempts[0].failure_class == "numeric_mismatch"
    fb = res.attempts[0].repair_feedback
    assert "target=" not in fb  # 정답 표기는 어떤 형태로도 누출되지 않는다


def test_reproduce_repairs_runtime_error_then_succeeds(tmp_path):
    llm = FakeClient([_plan_json(), _impl(raise_it=True), _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.attempts[0].failure_class == "runtime_error"


def test_build_repair_feedback_withholds_target_values():
    artifact = CodeArtifact(files={"main.py": "code"}, entrypoint="x", output_keys=["x"])
    result = ExecutionResult(status="ok", produced={"x": 2.0})
    claims = [TargetClaim(key="x", value=1.2345, tolerance=Tolerance(type="abs", value=0.01))]
    fb = _build_repair_feedback(artifact, result, verify(result, claims))
    assert "2.0" in fb            # 모델 자신의 산출값은 알려준다
    assert "1.2345" not in fb     # 정답 값은 절대 누출하지 않는다
    assert "withheld" in fb       # 블라인드임을 명시
    assert "too high" not in fb and "too low" not in fb  # 방향도 누출하지 않는다
    assert "0.7655" not in fb     # error_margin(|produced-target|)도 누출 금지 — 알면 정답 복원 가능


def test_reproduce_exhausts_iteration_budget(tmp_path):
    llm = FakeClient([_plan_json()] + [_impl(value=9.0)] * 3)  # always wrong
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=3))
    assert res.status == "failed"
    assert res.iterations_used == 3
    assert res.stop_reason == "budget_iterations"
    assert res.final_verdict is not None


def test_reproduce_all_runtime_errors_is_unreproducible(tmp_path):
    llm = FakeClient([_plan_json()] + [_impl(raise_it=True)] * 3)  # every attempt crashes, nothing ever runs ok
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=3))
    assert res.status == "unreproducible"
    assert res.iterations_used == 3
    assert all(a.failure_class == "runtime_error" for a in res.attempts)


def test_reproduce_handles_invalid_implementer_output_without_crashing(tmp_path):
    # the model returns invalid ImplementerOutput; complete_model retries once then raises,
    # so each implement attempt consumes 2 responses. reproduce must NOT propagate the error.
    llm = FakeClient([_plan_json()] + ["{}"] * 4)  # 1 plan + 2 implement attempts, each fails validation twice
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=2))
    assert res.status == "unreproducible"
    assert res.iterations_used == 2
    assert all(a.failure_class == "infra_error" for a in res.attempts)
    assert all(a.exec_status == "implement_error" for a in res.attempts)


def test_reproduce_best_attempt_is_returned_not_last(tmp_path):
    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[
            TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01)),
            TargetClaim(key="y", value=1.0, tolerance=Tolerance(type="abs", value=0.01)),
        ],
    )

    def _impl_xy(x, y):
        body = (
            "import json, os\n"
            f"vx = {x / 2!r} + {x / 2!r}\n"
            f"vy = {y / 2!r} + {y / 2!r}\n"
            "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': vx, 'y': vy}))\n"
        )
        return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})

    llm = FakeClient([_plan_json(), _impl_xy(1.0, 9.0), _impl_xy(9.0, 9.0)])  # iter0 score 0.5, iter1 score 0.0
    res = reproduce(recipe, llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=2))
    assert res.status == "partial"
    assert res.final_verdict.score == 0.5  # best (iter0), not last (iter1)


def test_reproduce_stops_on_time_budget(tmp_path):
    llm = FakeClient([_plan_json(), _impl(value=9.0)])  # one attempt then time runs out
    clock = _Clock([0.0, 0.0, 1000.0])  # start, iter0 check, iter1 check (over budget)
    res = reproduce(
        _recipe(), llm, LocalSubprocessExecutor(), tmp_path,
        budget=Budget(max_iterations=5, max_wall_time_s=10.0), monotonic=clock,
    )
    assert res.stop_reason == "budget_time"
    assert res.iterations_used == 1


def _echo_impl(value):
    """A gaming artifact: writes the value as a raw literal (echo)."""
    body = (
        "import json, os\n"
        f"open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({{'x': {value}}}))\n"
    )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})


def test_reproduce_rejects_echo_then_accepts_computed(tmp_path):
    llm = FakeClient([_plan_json(), _echo_impl(1.0), _impl(value=1.0)])  # 하드코딩 → 거부, 계산 → 승인
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.iterations_used == 2
    assert res.attempts[0].failure_class == "suspected_hardcode"
    assert res.attempts[0].verdict_status == "failed"  # echoed claim earns no credit -> failed
    fb = res.attempts[0].repair_feedback.lower()
    assert "hardcoded" in fb or "literal" in fb


def test_reproduce_all_echo_is_failed_not_reproduced(tmp_path):
    llm = FakeClient([_plan_json()] + [_echo_impl(1.0)] * 2)
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=2))
    assert res.status == "failed"          # 실행은 됐으나 신뢰 가능한 일치가 없음
    assert all(a.failure_class == "suspected_hardcode" for a in res.attempts)


def _two_claim_recipe():
    return ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[
            TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01)),
            TargetClaim(key="y", value=2.0, tolerance=Tolerance(type="abs", value=0.01)),
        ],
    )


def test_reproduce_partial_echo_scores_only_computed_claim(tmp_path):
    # x is hardcoded as a literal (echo); y is genuinely computed and its value
    # (2.0) does not appear as a literal anywhere in the source, so only x is
    # flagged -> x earns nothing, y passes -> partial, suspected_hardcode.
    body = (
        "import json, os\n"
        "x = 1.0\n"                       # literal echo of x's target (1.0)
        "y = 1.0 + 1.0\n"                 # computed; 2.0 never appears as a literal
        "open(os.environ['REPRO_RESULTS_PATH'], 'w').write(json.dumps({'x': x, 'y': y}))\n"
    )
    impl = json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})
    llm = FakeClient([_plan_json(), impl])
    res = reproduce(_two_claim_recipe(), llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=1))
    assert res.attempts[0].failure_class == "suspected_hardcode"
    assert res.attempts[0].score == 0.5            # only y (1 of 2 equal-weight claims) earns credit
    assert res.attempts[0].verdict_status == "partial"
    assert res.status == "partial"


def test_collapsed_outputs_hint_reaches_next_attempt(tmp_path):
    from repro.implementer import IMPLEMENT_SYSTEM
    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[
            TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01)),
            TargetClaim(key="y", value=2.0, tolerance=Tolerance(type="abs", value=0.01)),
        ],
    )
    collide = json.dumps({
        "files": {"main.py":
            "import json, os\n"
            "open(os.environ['REPRO_RESULTS_PATH'],'w').write(json.dumps({'x': 0.5, 'y': 0.5}))\n"},
        "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})
    # plan, attempt0 (collapsed outputs), attempt1 (same; only its prompt is inspected)
    llm = FakeClient([_plan_json(), collide, collide])
    reproduce(recipe, llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=2))
    impl_calls = [parts for (system, parts) in llm.calls if system == IMPLEMENT_SYSTEM]
    blob = " ".join(p["text"] for p in impl_calls[-1] if p["type"] == "text")
    assert "compute each separately" in blob          # collapse hint reached the repair prompt
    assert "x" in blob and "y" in blob                # the collapsed keys are named
    assert "1.0" not in blob and "2.0" not in blob    # blinding: hint adds no target values


def _impl_two(xval, yval, marker):
    # values are COMPUTED (sum of halves) so the echo critic does not flag them
    body = (
        "import json, os\n"
        f"# {marker}\n"
        f"x = {xval/2!r} + {xval/2!r}\n"
        f"y = {yval/2!r} + {yval/2!r}\n"
        "open(os.environ['REPRO_RESULTS_PATH'],'w').write(json.dumps({'x': x, 'y': y}))\n"
    )
    return json.dumps({"files": {"main.py": body}, "entrypoint": f"{sys.executable} main.py", "deps": [], "gpu": False})


def test_repair_branches_from_best_not_latest(tmp_path):
    from repro.implementer import IMPLEMENT_SYSTEM
    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[
            TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01)),
            TargetClaim(key="y", value=2.0, tolerance=Tolerance(type="abs", value=0.01)),
        ],
    )
    llm = FakeClient([
        _plan_json(),
        _impl_two(1.0, 5.0, "BEST_MARKER"),       # attempt0: x OK, y INCORRECT -> score 0.5 (best)
        _impl_two(7.0, 9.0, "REGRESSED_MARKER"),  # attempt1: both wrong -> score 0.0 (regression)
        _impl_two(7.0, 9.0, "ATT2_MARKER"),       # attempt2: consumed; its PROMPT is inspected
    ])
    reproduce(recipe, llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=3))
    impl_calls = [parts for (system, parts) in llm.calls if system == IMPLEMENT_SYSTEM]
    blob = " ".join(p["text"] for p in impl_calls[2] if p["type"] == "text")  # attempt2's prompt
    assert "BEST_MARKER" in blob            # feedback shows the BEST attempt's code (attempt0)
    assert "REGRESSED_MARKER" not in blob   # NOT the latest (regressed attempt1)
    assert "keys marked OK" in blob         # keep-OK framing present
    assert "2.0" not in blob                # blinding: y's withheld target never appears


def test_diversity_injected_after_two_stagnant_attempts(tmp_path):
    from repro.implementer import IMPLEMENT_SYSTEM
    recipe = _recipe()  # single claim x, target 1.0
    # every attempt computes x=5.0 (wrong, never improves past the first ok attempt)
    llm = FakeClient([_plan_json(), _impl(value=5.0), _impl(value=5.0), _impl(value=5.0), _impl(value=5.0)])
    reproduce(recipe, llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=4))
    impl_calls = [parts for (system, parts) in llm.calls if system == IMPLEMENT_SYSTEM]
    blob1 = " ".join(p["text"] for p in impl_calls[1] if p["type"] == "text")  # attempt1: stagnation 1
    blob3 = " ".join(p["text"] for p in impl_calls[3] if p["type"] == "text")  # attempt3: after stagnation>=2
    # attempt1 still gets branch-from-best feedback, not diversify
    assert "FUNDAMENTALLY DIFFERENT" not in blob1
    assert "keys marked OK" in blob1
    # attempt3 gets the diversify instruction (and not the branch-from-best framing)
    assert "FUNDAMENTALLY DIFFERENT" in blob3
    assert "keys marked OK" not in blob3


def test_stagnation_resets_on_improvement(tmp_path):
    from repro.implementer import IMPLEMENT_SYSTEM
    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[
            TargetClaim(key="x", value=1.0, tolerance=Tolerance(type="abs", value=0.01)),
            TargetClaim(key="y", value=2.0, tolerance=Tolerance(type="abs", value=0.01)),
        ],
    )
    # a0,a1 stagnate (both wrong); a2 IMPROVES (x becomes correct) -> resets stagnation;
    # so a3 must NOT diversify (without the reset it would, as in the all-stagnant test).
    llm = FakeClient([
        _plan_json(),
        _impl_two(5.0, 5.0, "A0"),
        _impl_two(5.0, 5.0, "A1"),
        _impl_two(1.0, 5.0, "A2"),  # x correct -> score 0.5 -> improved
        _impl_two(1.0, 5.0, "A3"),
    ])
    reproduce(recipe, llm, LocalSubprocessExecutor(), tmp_path, budget=Budget(max_iterations=4))
    impl_calls = [parts for (system, parts) in llm.calls if system == IMPLEMENT_SYSTEM]
    blob3 = " ".join(p["text"] for p in impl_calls[3] if p["type"] == "text")
    assert "FUNDAMENTALLY DIFFERENT" not in blob3  # improvement at a2 reset the counter


def _plan_json():
    import json as _j
    return _j.dumps({"approach": "a", "steps": ["s"], "pitfalls": ["p"]})


def test_reproduce_generates_plan_once_and_succeeds(tmp_path):
    llm = FakeClient([_plan_json(), _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert len(llm.calls) == 2  # 1 plan + 1 implement


def test_reproduce_reuses_plan_across_repair_attempts(tmp_path):
    llm = FakeClient([_plan_json(), _impl(value=2.0), _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"
    assert res.iterations_used == 2
    assert len(llm.calls) == 3  # 1 plan + 2 implements (plan NOT regenerated)


def test_reproduce_falls_back_when_plan_invalid(tmp_path):
    # plan response malformed (and its single retry) -> plan=None fallback, still implements
    llm = FakeClient(["not a plan", "still not", _impl(value=1.0)])
    res = reproduce(_recipe(), llm, LocalSubprocessExecutor(), tmp_path)
    assert res.status == "reproduced"


def test_reproduce_reports_mostly_reproduced_on_exhaustion(tmp_path):
    # 5 equal-weight claims; executor returns 4 correct + 1 wrong. The artifact
    # source has no numeric literals (nothing to echo), so on budget exhaustion the
    # best attempt is reported as mostly_reproduced (weighted score 0.8).
    recipe = ReproductionRecipe(
        governing_model="m", numerical_method="n",
        target_claims=[
            TargetClaim(key=f"c{i}", value=1.0, tolerance=Tolerance(type="abs", value=0.01))
            for i in range(5)
        ],
    )
    produced = {f"c{i}": 1.0 for i in range(4)}
    produced["c4"] = 99.0

    class FourOfFive:
        def run(self, artifact, run_dir):
            return ExecutionResult(status="ok", produced=produced)

    impl = json.dumps({"files": {"main.py": "pass\n"}, "entrypoint": "python main.py", "deps": [], "gpu": False})
    res = reproduce(recipe, FakeClient([_plan_json(), impl]), FourOfFive(), tmp_path, budget=Budget(max_iterations=1))
    assert res.status == "mostly_reproduced"
    assert res.final_verdict.score == 0.8
    assert res.stop_reason == "budget_iterations"
