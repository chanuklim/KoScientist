from __future__ import annotations

import math

from .schemas import ClaimVerdict, ExecutionResult, TargetClaim, Verdict


def _margin(target: float, produced: float, ttype: str) -> float:
    if ttype == "abs":
        return abs(produced - target)
    denom = abs(target)
    if denom == 0.0:  # relative tolerance undefined at zero -> fall back to absolute
        return abs(produced - target)
    return abs(produced - target) / denom


def verify(execution: ExecutionResult, claims: list[TargetClaim]) -> Verdict:
    executed = execution.status == "ok"
    per_claim: list[ClaimVerdict] = []
    for c in claims:
        produced = execution.produced.get(c.key) if executed else None
        if produced is None:
            per_claim.append(
                ClaimVerdict(key=c.key, target=c.value, produced=None, passed=False, error_margin=None)
            )
            continue
        margin = _margin(c.value, produced, c.tolerance.type)
        per_claim.append(
            ClaimVerdict(
                key=c.key,
                target=c.value,
                produced=produced,
                # inclusive boundary, robust to IEEE-754 noise; isclose with default
                # abs_tol=0 keeps zero-tolerance exact-match strict.
                passed=margin <= c.tolerance.value or math.isclose(margin, c.tolerance.value, rel_tol=1e-9),
                error_margin=margin,
            )
        )

    total = len(claims)
    passed = sum(1 for p in per_claim if p.passed)
    score = passed / total if total else 0.0
    if executed and total > 0 and passed == total:
        status = "reproduced"
    elif passed > 0:
        status = "partial"
    else:
        status = "failed"
    report = f"{passed}/{total} claims reproduced (score={score:.2f}), exec={execution.status}"
    return Verdict(per_claim=per_claim, score=score, status=status, report=report)
