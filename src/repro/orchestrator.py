from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Optional

from pydantic import ValidationError

from .critic import find_collapsed_outputs, find_echoed_outputs
from .executor import Executor
from .implementer import implement_recipe
from .planner import make_plan
from .llm import LLMClient
from .schemas import (
    Attempt,
    Budget,
    CodeArtifact,
    ExecutionResult,
    ReproduceResult,
    ReproductionRecipe,
    Verdict,
)
from .verifier import verify

_FEEDBACK_LOG_CHARS = 500
_STAGNATION_LIMIT = 2  # consecutive non-improving attempts before forcing a different approach


def _classify(result: ExecutionResult, verdict: Verdict, echoed: list[str]) -> str:
    if echoed:
        return "suspected_hardcode"
    if result.status == "ok":
        return "none" if verdict.status == "reproduced" else "numeric_mismatch"
    return result.status  # runtime_error | timeout | infra_error


def _build_repair_feedback(artifact: CodeArtifact, result: ExecutionResult, verdict: Verdict) -> str:
    prev_code = "\n\n".join(f"# FILE: {path}\n{content}" for path, content in artifact.files.items())
    header = "Your previous attempt did not reproduce the target results. The code you wrote was:\n" + prev_code
    if result.status != "ok":
        diag = f"\n\nIt failed to run (status={result.status}). stderr (tail):\n{result.logs.stderr[-2000:]}"
    else:
        # Blind repair: never reveal target values or direction (that would let the
        # model bisect to the answer). Only its own outputs + pass/fail per key.
        rows = [
            f"- {cv.key}: your code produced {cv.produced} ({'OK' if cv.passed else 'INCORRECT'})"
            for cv in verdict.per_claim
        ]
        diag = (
            "\n\nThis is your best attempt so far. It ran, but some outputs did not match the "
            "withheld reference values within tolerance:\n"
            + "\n".join(rows)
            + "\nKeep the computation for the keys marked OK unchanged; change only the keys marked "
            "INCORRECT. The reference values are withheld for blind verification. Do not guess or tune "
            "numbers — re-derive the incorrect computations from the recipe's governing model and "
            "numerical method."
        )
    return (
        header
        + diag
        + "\n\nFix the code so every target value matches. Keep the output contract: write a JSON "
        "object to $REPRO_RESULTS_PATH with exactly the same keys (numeric values)."
    )


def reproduce(
    recipe: ReproductionRecipe,
    llm: LLMClient,
    executor: Executor,
    work_dir,
    *,
    budget: Optional[Budget] = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> ReproduceResult:
    budget = budget or Budget()
    work_dir = Path(work_dir)

    attempts: list[Attempt] = []
    feedback: Optional[str] = None
    last_artifact: Optional[CodeArtifact] = None  # most recent artifact (may have failed)
    last_verdict: Optional[Verdict] = None
    best_verdict: Optional[Verdict] = None  # best among attempts that actually ran
    best_artifact: Optional[CodeArtifact] = None  # the artifact that produced best_verdict
    best_result: Optional[ExecutionResult] = None  # the execution that produced best_verdict
    stagnation = 0  # consecutive attempts that did not improve on best (drives diversity injection)
    stop_reason = "budget_iterations"
    start = monotonic()

    # One blind, method-level plan, reused across repair attempts. Planning failure
    # is non-fatal: fall back to plan=None (the pre-plan code path).
    try:
        plan = make_plan(recipe, llm)
    except ValidationError:
        plan = None

    for i in range(budget.max_iterations):
        if monotonic() - start > budget.max_wall_time_s:
            stop_reason = "budget_time"
            break

        # The implementer can fail to return a valid artifact (bad LLM output even
        # after retry). Record it as a structured attempt and keep going rather than
        # crashing the loop — the caller always gets a ReproduceResult.
        try:
            artifact = implement_recipe(recipe, llm, feedback=feedback, plan=plan)
        except ValidationError as exc:
            attempt = Attempt(
                index=i,
                exec_status="implement_error",
                verdict_status="failed",
                score=0.0,
                failure_class="infra_error",
                repair_feedback="implementer returned invalid output"[:_FEEDBACK_LOG_CHARS],
            )
            attempts.append(attempt)
            feedback = (
                "Your previous response was not a valid implementation object. Return a JSON object "
                f"with keys files, entrypoint, deps, gpu. Error: {exc}"
            )
            continue

        last_artifact = artifact
        result = executor.run(artifact, work_dir / f"attempt_{i}")
        echoed = find_echoed_outputs(artifact, result.produced) if result.status == "ok" else []
        verdict = verify(result, recipe.target_claims, echoed_keys=set(echoed))
        last_verdict = verdict

        attempt = Attempt(
            index=i,
            exec_status=result.status,
            verdict_status=verdict.status,
            score=verdict.score,
            failure_class=_classify(result, verdict, echoed),
        )
        attempts.append(attempt)

        if verdict.status == "reproduced":
            # reproduced implies no echoed claim (an echoed claim is scored as failed),
            # so no separate hardcode gate is needed here.
            return ReproduceResult(
                status="reproduced",
                attempts=attempts,
                final_verdict=verdict,
                final_artifact=artifact,
                iterations_used=len(attempts),
                stop_reason="reproduced",
            )

        improved = result.status == "ok" and (best_verdict is None or verdict.score > best_verdict.score)
        if improved:
            best_verdict = verdict
            best_artifact = artifact
            best_result = result
            stagnation = 0
        else:
            stagnation += 1

        if stagnation >= _STAGNATION_LIMIT:
            # Branch-from-best has stalled: spend ONE attempt exploring a different
            # approach (do not seed it with the best code), then resume. Reset so this
            # fires at most once per _STAGNATION_LIMIT attempts.
            stagnation = 0
            feedback = (
                "Your last attempts converged to the same result without matching the "
                "targets. Discard the previous code and try a FUNDAMENTALLY DIFFERENT "
                "method, derivation, or algorithm for the quantities that are still "
                "incorrect. Re-derive from the recipe's governing model and numerical method."
            )
        else:
            # Seed the NEXT attempt from the BEST successful attempt so far, not the latest:
            # a regressed or crashed attempt should not become the base the model builds on.
            # (The current attempt's scoring above is unchanged.)
            if best_artifact is not None:
                base_artifact, base_result, base_verdict = best_artifact, best_result, best_verdict
            else:
                base_artifact, base_result, base_verdict = artifact, result, verdict
            base_echoed = (
                find_echoed_outputs(base_artifact, base_result.produced)
                if base_result.status == "ok" else []
            )
            if base_echoed:
                feedback = (
                    "Echo check failed: the value(s) for "
                    + ", ".join(base_echoed)
                    + " appear as literal constants in your source code. Hardcoded or guessed results "
                    "earn no credit even when they match. COMPUTE each quantity from the recipe's "
                    "governing model and numerical method, then write the computed variable to "
                    "$REPRO_RESULTS_PATH."
                )
            else:
                feedback = _build_repair_feedback(base_artifact, base_result, base_verdict)
            base_collapsed = (
                find_collapsed_outputs(base_result.produced)
                if base_result.status == "ok" else []
            )
            if base_collapsed:
                feedback += (
                    "\n\nThese output keys hold identical values but are distinct quantities — "
                    "compute each separately: " + ", ".join(base_collapsed) + "."
                )
        attempt.repair_feedback = feedback[:_FEEDBACK_LOG_CHARS]

    # On exhaustion, report the BEST executed attempt so status, final_verdict and
    # final_artifact are mutually consistent. If nothing ran, it's unreproducible.
    if best_verdict is not None:
        return ReproduceResult(
            status=best_verdict.status,  # mostly_reproduced, partial, or failed
            attempts=attempts,
            final_verdict=best_verdict,
            final_artifact=best_artifact,
            iterations_used=len(attempts),
            stop_reason=stop_reason,
        )
    had_ok_execution = any(a.exec_status == "ok" for a in attempts)
    return ReproduceResult(
        # ran but no trusted match -> failed; never even executed -> unreproducible
        status="failed" if had_ok_execution else "unreproducible",
        attempts=attempts,
        final_verdict=last_verdict,
        final_artifact=last_artifact,
        iterations_used=len(attempts),
        stop_reason=stop_reason,
    )
