from __future__ import annotations

import ast
import math
import re

from .schemas import CodeArtifact

# A produced value matching a source literal this closely is treated as an echo.
_REL_TOL = 1e-9
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _close(value: float, lit: float) -> bool:
    return value == lit or math.isclose(value, lit, rel_tol=_REL_TOL, abs_tol=0.0)


def find_collapsed_outputs(produced: dict[str, float]) -> list[str]:
    """Keys whose produced value equals another key's value — distinct quantities
    collapsed onto a single computation. Zero is exempt (ubiquitous and often a
    legitimate result; cf. the echo critic) and non-finite values are ignored.
    Feedback-only signal: it never affects scoring."""
    items = [
        (k, float(v))
        for k, v in produced.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
        and math.isfinite(v) and v != 0.0
    ]
    flagged: set[str] = set()
    for i, (ka, va) in enumerate(items):
        for kb, vb in items[i + 1:]:
            if _close(va, vb):
                flagged.add(ka)
                flagged.add(kb)
    return sorted(flagged)


def _literals_by_regex(source: str) -> list[float]:
    out: list[float] = []
    for tok in _NUM_RE.findall(source):
        try:
            out.append(float(tok))
        except ValueError:
            pass
    return out


def _as_literal(node: ast.AST) -> float | None:
    """Return the float value if node is a numeric literal, a negated literal, or a
    float()/int() wrapper around one — else None. (Not a general evaluator: a
    computed expression like ``0.1 + 0.0623`` returns None, which is the point.)"""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _as_literal(node.operand)
        return -inner if inner is not None else None
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in ("float", "int")
        and len(node.args) == 1
    ):
        return _as_literal(node.args[0])
    return None


def _literal_or_call(node: ast.AST, func_returns: dict[str, set[float]]) -> set[float]:
    """Literal(s) a node carries directly: itself if a literal, or the literals a
    called local function returns (``f()`` where ``def f(): return <literal>``)."""
    lit = _as_literal(node)
    if lit is not None:
        return {lit}
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return set(func_returns.get(node.func.id, ()))
    return set()


def _candidates(
    node: ast.AST,
    name_literals: dict[str, set[float]],
    func_returns: dict[str, set[float]],
) -> set[float]:
    """Literal float(s) a value node could carry: a direct literal, a called
    function's returned literal, or the literals assigned to it if it is a bare
    variable (one hop of variable / function-return indirection)."""
    direct = _literal_or_call(node, func_returns)
    if direct:
        return direct
    if isinstance(node, ast.Name):
        return set(name_literals.get(node.id, ()))
    return set()


def _echoed_keys_python(source: str, produced: dict[str, float]) -> set[str]:
    """Flag a key only when its produced value appears as a literal in an
    answer-bearing position tied to that key: an output-dict entry keyed by the
    name, a subscript assignment ``d['key'] = literal``, or an assignment to a
    variable named like the key. Structural literals (loop bounds, ``1/n``,
    indices, comments) are ignored because they are not associated with any key.

    Indirection followed: a direct literal, a literal returned by a called local
    function (``{'k': f()}`` with ``def f(): return <lit>``), and one hop through
    a variable. Deeper chains can still evade, but the implementer is blinded from
    target values, so echoing a *correct* answer means surfacing a memorized
    constant, which almost always lands in one of these key-associated positions."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        lits = _literals_by_regex(source)
        return {k for k, v in produced.items() if v != 0.0 and any(_close(v, lit) for lit in lits)}

    # function name -> literal floats it returns directly (def f(): return <lit>)
    func_returns: dict[str, set[float]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            lits = {
                _as_literal(sub.value)
                for sub in ast.walk(node)
                if isinstance(sub, ast.Return) and sub.value is not None
            }
            lits.discard(None)
            if lits:
                func_returns[node.name] = lits  # type: ignore[assignment]

    # var name -> literal floats assigned to it (literal RHS or a literal-returning call)
    name_literals: dict[str, set[float]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            cands = _literal_or_call(node.value, func_returns)
            if cands:
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        name_literals.setdefault(tgt.id, set()).update(cands)

    # output key -> literal floats associated with it
    key_literals: dict[str, set[float]] = {}

    def associate(key: str, value_node: ast.AST) -> None:
        cands = _candidates(value_node, name_literals, func_returns)
        if cands:
            key_literals.setdefault(key, set()).update(cands)

    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    associate(k.value, v)
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if (
                    isinstance(tgt, ast.Subscript)
                    and isinstance(tgt.slice, ast.Constant)
                    and isinstance(tgt.slice.value, str)
                ):
                    associate(tgt.slice.value, node.value)
                elif isinstance(tgt, ast.Name):
                    associate(tgt.id, node.value)

    flagged: set[str] = set()
    for key, value in produced.items():
        if value == 0.0:
            continue  # 0/0.0 are ubiquitous; a genuinely zero result is no evidence of echoing
        if any(_close(value, lit) for lit in key_literals.get(key, ())):
            flagged.add(key)
    return flagged


def find_echoed_outputs(artifact: CodeArtifact, produced: dict[str, float]) -> list[str]:
    """Keys whose produced value appears as a hardcoded/echoed result rather than a
    computed one. For Python files the value must sit in a position tied to the
    output key (output-dict entry, subscript assignment, or key-named variable);
    non-Python files fall back to a conservative scan that flags any matching
    literal (an exact answer smuggled into a data file is itself suspicious)."""
    flagged: set[str] = set()
    for path, content in artifact.files.items():
        if path.endswith(".py"):
            flagged.update(_echoed_keys_python(content, produced))
        else:
            lits = _literals_by_regex(content)
            flagged.update(
                k for k, v in produced.items() if v != 0.0 and any(_close(v, lit) for lit in lits)
            )
    # preserve produced-dict order for stable output
    return [k for k in produced if k in flagged]
