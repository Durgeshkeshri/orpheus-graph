"""The condition language.

A condition is a small expression tree stored as a restricted subset of
JsonLogic. It is data: it can be saved, compared, validated and drawn, and it has no side
effects. Python spellings (``S("n") > 8``) build the tree; :func:`evaluate` runs it with
semantics that are stricter than JavaScript's (no coercion, an empty slot compares false).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol

from orpheus_graph.errors import ConditionError

MAX_DEPTH = 32
MAX_NODES = 256
MAX_MATCH_TEXT = 1000
MAX_PATTERN_LENGTH = 200

CONTEXT_PREFIX = "$context."
CONSTANT_PREFIX = "$constants."
RUNTIME_PREFIX = "$runtime."

_COMPARISONS = ("==", "!=", "<", "<=", ">", ">=")
_OPERATORS = frozenset(
    {
        "var", "==", "!=", "===", "!==", "<", "<=", ">", ">=", "in", "!", "and", "or",
        "matches", "filled", "empty", "py",
    }
)


def _unwrap(value: Any) -> Any:
    if isinstance(value, Operand):
        return value.expr
    if isinstance(value, Condition):
        return value.expr
    if isinstance(value, tuple | list):
        return [_unwrap(item) for item in value]
    return value


class Condition:
    """A boolean expression tree. Build one with ``S``, ``X``, ``K``, ``R`` and ``C``."""

    __slots__ = ("expr",)

    def __init__(self, expr: Any) -> None:
        self.expr = expr

    # A condition is an object, not a bool: ``8 < S("n") < 40`` and ``if S("n") > 3:``
    # would otherwise silently test the wrong thing.
    def __bool__(self) -> bool:
        raise TypeError(
            "a Condition has no truth value; combine conditions with C.all(...), "
            "C.any(...) and C.not_(...), not with 'and', 'or', 'not', 'if' or chained comparisons"
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Condition) and self.expr == other.expr

    def __hash__(self) -> int:
        return hash(json.dumps(self.expr, sort_keys=True, default=str))

    def __repr__(self) -> str:
        return f"Condition({render(self.expr)})"

    def to_dict(self) -> Any:
        return self.expr

    # -- combinators ---------------------------------------------------------------

    @staticmethod
    def all(*conditions: Condition) -> Condition:
        return Condition({"and": [_unwrap(c) for c in conditions]})

    @staticmethod
    def any(*conditions: Condition) -> Condition:
        return Condition({"or": [_unwrap(c) for c in conditions]})

    @staticmethod
    def not_(condition: Condition) -> Condition:
        return Condition({"!": [_unwrap(condition)]})

    @staticmethod
    def always() -> Condition:
        return Condition(True)

    @staticmethod
    def py(name: str, reads: Iterable[str] = (), label: str | None = None) -> Condition:
        """Escape hatch: a function registered by name. It must declare the slots it reads."""
        expr: dict[str, Any] = {"py": name, "reads": list(reads)}
        if label is not None:
            expr["label"] = label
        return Condition(expr)


C = Condition


class Operand:
    """Something a condition can read: a slot, a context value, a constant or a runtime fact."""

    __slots__ = ("key",)
    prefix = ""

    def __init__(self, key: str) -> None:
        self.key = key

    @property
    def name(self) -> str:
        return f"{self.prefix}{self.key}"

    @property
    def expr(self) -> dict[str, str]:
        return {"var": self.name}

    def _compare(self, op: str, other: Any) -> Condition:
        return Condition({op: [self.expr, _unwrap(other)]})

    def __eq__(self, other: object) -> Condition:  # type: ignore[override]
        return self._compare("==", other)

    def __ne__(self, other: object) -> Condition:  # type: ignore[override]
        return self._compare("!=", other)

    def __lt__(self, other: Any) -> Condition:
        return self._compare("<", other)

    def __le__(self, other: Any) -> Condition:
        return self._compare("<=", other)

    def __gt__(self, other: Any) -> Condition:
        return self._compare(">", other)

    def __ge__(self, other: Any) -> Condition:
        return self._compare(">=", other)

    def __hash__(self) -> int:
        return hash((type(self).__name__, self.key))

    def __bool__(self) -> bool:
        raise TypeError(f"{type(self).__name__}({self.key!r}) has no truth value; compare it first")

    def is_(self, value: Any) -> Condition:
        """Identity comparison: ``is_(True)`` does not match ``1``. Use ``empty()`` for None."""
        if value is None:
            raise ValueError("use .empty() or .filled() to test for no value, not .is_(None)")
        return self._compare("===", value)

    def in_(self, values: Iterable[Any]) -> Condition:
        return Condition({"in": [self.expr, list(values)]})

    def not_in(self, values: Iterable[Any]) -> Condition:
        """True when filled and not one of ``values``; false while empty, like ``!=``."""
        return Condition({"and": [{"filled": self.expr},
                                  {"!": [{"in": [self.expr, list(values)]}]}]})

    def contains(self, item: Any) -> Condition:
        return Condition({"in": [_unwrap(item), self.expr]})

    def matches(self, pattern: str) -> Condition:
        return Condition({"matches": [self.expr, pattern]})

    def filled(self) -> Condition:
        return Condition({"filled": self.name})

    def empty(self) -> Condition:
        return Condition({"empty": self.name})

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.key!r})"


class SlotRef(Operand):
    prefix = ""


class ContextRef(Operand):
    prefix = CONTEXT_PREFIX


class ConstantRef(Operand):
    prefix = CONSTANT_PREFIX


class RuntimeRef(Operand):
    prefix = RUNTIME_PREFIX


S = SlotRef
X = ContextRef
K = ConstantRef


class _Runtime:
    """``R``: facts the engine keeps about the session."""

    @property
    def attempts(self) -> RuntimeRef:
        return RuntimeRef("attempts")

    @property
    def node_elapsed_s(self) -> RuntimeRef:
        return RuntimeRef("node_elapsed_s")

    @property
    def previous_node(self) -> RuntimeRef:
        return RuntimeRef("previous_node")

    def visits(self, node: str) -> RuntimeRef:
        return RuntimeRef(f"visits.{node}")


R = _Runtime()


# ---- evaluation ---------------------------------------------------------------------


class Environment(Protocol):
    """What the evaluator needs from the session and graph."""

    def lookup(self, name: str) -> Any: ...

    def call_function(self, name: str) -> Any: ...

    def is_sensitive(self, name: str) -> bool: ...


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _equal(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return False
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return bool(left == right)


def _ordered(op: str, left: Any, right: Any) -> bool:
    if _is_number(left) and _is_number(right) or isinstance(left, str) and isinstance(right, str):
        if op == "<":
            return bool(left < right)
        if op == "<=":
            return bool(left <= right)
        if op == ">":
            return bool(left > right)
        return bool(left >= right)
    return False


def _contained(needle: Any, haystack: Any) -> bool:
    if needle is None or haystack is None:
        return False
    if isinstance(haystack, list | tuple):
        return any(_equal(needle, item) for item in haystack)
    if isinstance(haystack, str) and isinstance(needle, str):
        return needle in haystack
    return False


@lru_cache(maxsize=256)
def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def evaluate(expr: Any, env: Environment, _depth: int = 0) -> Any:
    """Evaluate a stored expression. Raises :class:`ConditionError` for malformed input."""
    if _depth > MAX_DEPTH:
        raise ConditionError("condition is nested too deeply", expr=expr)
    if expr is None or isinstance(expr, bool | int | float | str):
        return expr
    if isinstance(expr, list):
        return [evaluate(item, env, _depth + 1) for item in expr]
    if not isinstance(expr, Mapping):
        raise ConditionError(f"unsupported value in condition: {expr!r}", expr=expr)
    if "py" in expr:
        return bool(env.call_function(str(expr["py"])))
    if len(expr) != 1:
        raise ConditionError("an operator object must have exactly one key", expr=expr)
    op, raw = next(iter(expr.items()))
    if op not in _OPERATORS:
        raise ConditionError(f"unknown operator {op!r}", expr=expr)
    if op == "var":
        return env.lookup(str(raw))
    if op in ("filled", "empty"):
        name = raw["var"] if isinstance(raw, Mapping) else raw
        is_filled = env.lookup(str(name)) is not None
        return is_filled if op == "filled" else not is_filled
    args = raw if isinstance(raw, list) else [raw]
    if op == "and":
        return all(bool(evaluate(a, env, _depth + 1)) for a in args)
    if op == "or":
        return any(bool(evaluate(a, env, _depth + 1)) for a in args)
    if op == "!":
        if len(args) != 1:
            raise ConditionError("'!' takes one argument", expr=expr)
        return not bool(evaluate(args[0], env, _depth + 1))
    if len(args) != 2:
        raise ConditionError(f"{op!r} takes two arguments", expr=expr)
    left = evaluate(args[0], env, _depth + 1)
    right = evaluate(args[1], env, _depth + 1)
    if op == "==":
        return _equal(left, right)
    if op == "!=":
        return left is not None and right is not None and not _equal(left, right)
    if op == "===":
        return type(left) is type(right) and bool(left == right)
    if op == "!==":
        return not (type(left) is type(right) and bool(left == right))
    if op in ("<", "<=", ">", ">="):
        return _ordered(op, left, right)
    if op == "in":
        return _contained(left, right)
    if op == "matches":
        if not isinstance(left, str) or not isinstance(right, str):
            return False
        return _compile(right).search(left[:MAX_MATCH_TEXT]) is not None
    raise ConditionError(f"unhandled operator {op!r}", expr=expr)  # pragma: no cover


# ---- static analysis -----------------------------------------------------------------


@dataclass
class References:
    """What an expression reads, found without evaluating it."""

    slots: set[str] = field(default_factory=set)
    context: set[str] = field(default_factory=set)
    constants: set[str] = field(default_factory=set)
    runtime: set[str] = field(default_factory=set)
    functions: set[str] = field(default_factory=set)
    opaque: bool = False
    operators: set[str] = field(default_factory=set)
    size: int = 0
    depth: int = 0
    patterns: list[str] = field(default_factory=list)


def _note_name(refs: References, name: str) -> None:
    if name.startswith(CONTEXT_PREFIX):
        refs.context.add(name[len(CONTEXT_PREFIX):])
    elif name.startswith(CONSTANT_PREFIX):
        refs.constants.add(name[len(CONSTANT_PREFIX):])
    elif name.startswith(RUNTIME_PREFIX):
        refs.runtime.add(name[len(RUNTIME_PREFIX):])
    else:
        refs.slots.add(name)


def references(expr: Any) -> References:
    """Collect everything ``expr`` reads. Also measures size and depth."""
    refs = References()

    def walk(node: Any, depth: int) -> None:
        refs.size += 1
        refs.depth = max(refs.depth, depth)
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, Mapping):
            return
        if "py" in node:
            refs.opaque = True
            refs.functions.add(str(node["py"]))
            for slot in node.get("reads", []):
                _note_name(refs, str(slot))
            return
        for op, arg in node.items():
            refs.operators.add(str(op))
            if op == "var" and isinstance(arg, str):
                _note_name(refs, arg)
            elif op in ("filled", "empty"):
                _note_name(refs, str(arg["var"] if isinstance(arg, Mapping) else arg))
            elif op == "matches" and isinstance(arg, list) and len(arg) == 2:
                if isinstance(arg[1], str):
                    refs.patterns.append(arg[1])
                walk(arg[0], depth + 1)
            else:
                walk(arg, depth + 1)

    walk(expr, 1)
    return refs


def structural_problems(expr: Any) -> list[str]:
    """Static checks on a stored expression: operators, size, depth, regular expressions."""
    problems: list[str] = []
    refs = references(expr)
    unknown = sorted(refs.operators - _OPERATORS)
    if unknown:
        problems.append(f"unknown operator(s): {', '.join(unknown)}")
    if refs.depth > MAX_DEPTH:
        problems.append(f"condition is nested {refs.depth} deep (limit {MAX_DEPTH})")
    if refs.size > MAX_NODES:
        problems.append(f"condition has {refs.size} parts (limit {MAX_NODES})")
    for pattern in refs.patterns:
        problems.extend(pattern_problems(pattern))
    return problems


_NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*}](?:[^()\\]|\\.)*\)\s*[+*{]")
_BACKREFERENCE = re.compile(r"\\[1-9]|\(\?P=|\\k<")
_LOOKAROUND = re.compile(r"\(\?<?[=!]")


def pattern_problems(pattern: str) -> list[str]:
    """Reject regular expressions outside the safe subset (no catastrophic backtracking)."""
    if len(pattern) > MAX_PATTERN_LENGTH:
        return [f"pattern is {len(pattern)} characters (limit {MAX_PATTERN_LENGTH})"]
    problems: list[str] = []
    try:
        re.compile(pattern)
    except re.error as exc:
        return [f"pattern {pattern!r} is not a valid regular expression: {exc}"]
    if _NESTED_QUANTIFIER.search(pattern):
        problems.append(f"pattern {pattern!r} has a nested quantifier")
    if _BACKREFERENCE.search(pattern):
        problems.append(f"pattern {pattern!r} uses a backreference")
    if _LOOKAROUND.search(pattern):
        problems.append(f"pattern {pattern!r} uses a lookaround")
    return problems


# ---- rendering -----------------------------------------------------------------------


def _short_name(name: str) -> str:
    for prefix in (CONTEXT_PREFIX, CONSTANT_PREFIX, RUNTIME_PREFIX):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _literal(value: Any) -> str:
    return json.dumps(value) if isinstance(value, str | list | dict) else repr(value).lower() \
        if isinstance(value, bool) or value is None else repr(value)


def render(expr: Any, env: Environment | None = None) -> str:
    """Write an expression as text. With ``env``, values are shown and sensitive ones masked."""

    def operand(node: Any) -> str:
        if isinstance(node, Mapping) and "var" in node:
            name = str(node["var"])
            if env is None:
                return _short_name(name)
            if env.is_sensitive(name):
                return f"{_short_name(name)}(***)"
            value = env.lookup(name)
            shown = "empty" if value is None else _literal(value)
            return f"{_short_name(name)}({shown})"
        if isinstance(node, bool):                 # a value in a comparison, not a whole condition
            return "true" if node else "false"
        return text(node)

    def text(node: Any) -> str:
        if isinstance(node, bool):
            return "always" if node else "never"
        if not isinstance(node, Mapping):
            return _literal(node)
        if "py" in node:
            return f"py:{node.get('label') or node['py']}"
        op, arg = next(iter(node.items()))
        if op == "var":
            return operand(node)
        if op in ("filled", "empty"):
            ref = {"var": arg["var"] if isinstance(arg, Mapping) else arg}
            return f"{operand(ref)} {op}"
        args = arg if isinstance(arg, list) else [arg]
        if op in ("and", "or"):
            return f" {op} ".join(f"({text(a)})" if isinstance(a, Mapping) and
                                  next(iter(a)) in ("and", "or") else text(a) for a in args)
        if op == "!":
            return f"not ({text(args[0])})"
        if len(args) == 2:
            word = {"===": "is", "!==": "is not", "in": "in", "matches": "matches"}.get(op, op)
            return f"{operand(args[0])} {word} {operand(args[1])}"
        return f"{op}({', '.join(text(a) for a in args)})"

    return text(expr)
