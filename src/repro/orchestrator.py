from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Optional

from .executor import Executor
from .implementer import implement_recipe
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


def _classify(result: ExecutionResult, verdict: Verdict) -> str:
    if result.status == "ok":
        return "none" if verdict.status == "reproduced" else "numeric_mismatch"
    return result.status  # runtime_error | timeout | infra_error


def _build_repair_feedback(artifact: CodeArtifact, result: ExecutionResult, verdict: Verdict) -> str:
    prev_code = "\n\n".join(f"# FILE: {path}\n{content}" for path, content in artifact.files.items())
    header = "Your previous attempt did not reproduce the target results. The code you wrote was:\n" + prev_code
    if result.status != "ok":
        diag = f"\n\nIt failed to run (status={result.status}). stderr (tail):\n{result.logs.stderr[-2000:]}"
    else:
        rows = [
            f"- {cv.key}: target={cv.target}, produced={cv.produced} ({'OK' if cv.passed else 'MISMATCH'})"
            for cv in verdict.per_claim
        ]
        diag = "\n\nIt ran but these results did not match within tolerance:\n" + "\n".join(rows)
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
    final_artifact: Optional[CodeArtifact] = None
    last_verdict: Optional[Verdict] = None
    best_verdict: Optional[Verdict] = None  # best among attempts that actually ran
    stop_reason = "budget_iterations"
    start = monotonic()

    for i in range(budget.max_iterations):
        if monotonic() - start > budget.max_wall_time_s:
            stop_reason = "budget_time"
            break

        artifact = implement_recipe(recipe, llm, feedback=feedback)
        final_artifact = artifact
        result = executor.run(artifact, work_dir / f"attempt_{i}")
        verdict = verify(result, recipe.target_claims)
        last_verdict = verdict

        attempt = Attempt(
            index=i,
            exec_status=result.status,
            verdict_status=verdict.status,
            score=verdict.score,
            failure_class=_classify(result, verdict),
        )
        attempts.append(attempt)

        if verdict.status == "reproduced":
            return ReproduceResult(
                status="reproduced",
                attempts=attempts,
                final_verdict=verdict,
                final_artifact=artifact,
                iterations_used=len(attempts),
                stop_reason="reproduced",
            )

        if result.status == "ok" and (best_verdict is None or verdict.score > best_verdict.score):
            best_verdict = verdict

        feedback = _build_repair_feedback(artifact, result, verdict)
        attempt.repair_feedback = feedback[:_FEEDBACK_LOG_CHARS]

    if best_verdict is not None:
        status = best_verdict.status  # partial or failed (an attempt ran but did not reproduce)
    else:
        status = "unreproducible"  # no attempt ever executed successfully

    return ReproduceResult(
        status=status,
        attempts=attempts,
        final_verdict=last_verdict,
        final_artifact=final_artifact,
        iterations_used=len(attempts),
        stop_reason=stop_reason,
    )
