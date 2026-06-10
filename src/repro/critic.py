from __future__ import annotations

import ast
import math
import re

from .schemas import CodeArtifact

# A produced value matching a source literal this closely is treated as an echo.
_REL_TOL = 1e-9
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _literals_by_regex(source: str) -> list[float]:
    out: list[float] = []
    for tok in _NUM_RE.findall(source):
        try:
            out.append(float(tok))
        except ValueError:
            pass
    return out


def _literals_in_python(source: str) -> list[float]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _literals_by_regex(source)
    out: list[float] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            out.append(float(node.value))
        # negative literals parse as UnaryOp(USub, Constant)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
            v = node.operand.value
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(-float(v))
    return out


def find_echoed_outputs(artifact: CodeArtifact, produced: dict[str, float]) -> list[str]:
    """Keys whose produced value appears (near-)exactly as a numeric literal in the
    artifact source — the signature of a hardcoded/echoed result rather than a
    computed one. Known false-positive: a computed result that coincides with a
    legitimate parameter literal to full float precision (rare for real physics)."""
    literals: list[float] = []
    for path, content in artifact.files.items():
        if path.endswith(".py"):
            literals.extend(_literals_in_python(content))
        else:
            literals.extend(_literals_by_regex(content))
    flagged: list[str] = []
    for key, value in produced.items():
        if value == 0.0:
            continue  # 0/0.0 literals are ubiquitous (initializers, comparisons);
            # a genuinely zero result matching them is no evidence of echoing
        if any(value == lit or math.isclose(value, lit, rel_tol=_REL_TOL, abs_tol=0.0) for lit in literals):
            flagged.append(key)
    return flagged
