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


_IMPORTANCE_WEIGHT = {"primary": 2.0, "secondary": 1.0}
_MOSTLY_THRESHOLD = 0.8


def verify(
    execution: ExecutionResult,
    claims: list[TargetClaim],
    *,
    echoed_keys: frozenset[str] | set[str] = frozenset(),
) -> Verdict:
    executed = execution.status == "ok"
    per_claim: list[ClaimVerdict] = []
    total_weight = 0.0
    passed_weight = 0.0
    for c in claims:
        weight = _IMPORTANCE_WEIGHT.get(c.importance, 1.0)
        total_weight += weight
        echoed = c.key in echoed_keys
        produced = execution.produced.get(c.key) if executed else None
        if produced is None:
            per_claim.append(
                ClaimVerdict(key=c.key, target=c.value, produced=None, passed=False,
                             error_margin=None, weight=weight, echoed=echoed)
            )
            continue
        margin = _margin(c.value, produced, c.tolerance.type)
        within = margin <= c.tolerance.value or math.isclose(margin, c.tolerance.value, rel_tol=1e-9)
        # An echoed value earns no credit even if numerically within tolerance:
        # a hardcoded constant is not a computation. The margin is still recorded
        # so triage can see it was a "correct" literal.
        passed = within and not echoed
        if passed:
            passed_weight += weight
        per_claim.append(
            ClaimVerdict(key=c.key, target=c.value, produced=produced, passed=passed,
                         error_margin=margin, weight=weight, echoed=echoed)
        )

    score = passed_weight / total_weight if total_weight else 0.0
    if executed and total_weight > 0 and passed_weight == total_weight:
        status = "reproduced"
    elif executed and score >= _MOSTLY_THRESHOLD:
        status = "mostly_reproduced"
    elif executed and score > 0:
        status = "partial"
    else:
        status = "failed"
    n_pass = sum(1 for p in per_claim if p.passed)
    report = f"weighted score={score:.2f} ({n_pass}/{len(claims)} claims passed), exec={execution.status}"
    return Verdict(per_claim=per_claim, score=score, status=status, report=report)
