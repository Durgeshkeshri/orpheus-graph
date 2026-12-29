"""``Flow``: describe a conversation as a class.

Everything declared in the class body is named after the attribute it is assigned to,
then compiled into a :class:`GraphBuilder` and frozen when the class is created, so a mistake
fails at import time with the validator's full report::

    class Survey(Flow, version="1.0.0"):
        rating = Int(min=1, max=5)
        low = Constant(2)

        ask_rating = Ask("How was the call, from 1 to 5?", slot=rating, retries=2)
        thanks = Say("Thank you!", wait=True)
        sorry = Say("I'm sorry to hear that.", wait=True)
        end = Finish()

        ask_rating.go(sorry, when=rating <= low, end_reason="unhappy")
        ask_rating.go(thanks, when=rating > low, end_reason="completed")
        thanks >> end
        sorry >> end

    call = Survey.call("call-123")     # a Dialogue; or use Survey.graph with an Engine
"""

from __future__ import annotations

import re
from typing import Any

from orpheus_graph.errors import GraphBuildError
from orpheus_graph.flow.declarations import (
    Constant,
    Interrupt,
    SlotDeclaration,
    Step,
    _Named,
)
from orpheus_graph.graph.builder import GraphBuilder
from orpheus_graph.graph.model import Graph
from orpheus_graph.graph.slot import Slot
from orpheus_graph.types import STAY, Scope, _Stay

_BUILDER_SETTINGS = {
    "version", "content", "functions", "slot_acceptance", "batch_mode", "error_policy",
    "max_hops", "max_path_length", "max_slot_history", "sensitive_context", "meta",
}


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


class _Namespace(dict[str, Any]):
    """Class-body namespace that names each declaration the moment it is assigned.

    Naming at assignment (not after the class is built) is what lets later lines in the same
    body use ``party_size > 8`` with the right name already in place.
    """

    def __setitem__(self, key: str, value: Any) -> None:
        if isinstance(value, _Named):
            value._bind(key)
        super().__setitem__(key, value)


class FlowMeta(type):
    @classmethod
    def __prepare__(cls, name: str, bases: tuple[type, ...], /, **kwargs: Any) -> _Namespace:
        return _Namespace()

    def __new__(
        metacls, name: str, bases: tuple[type, ...], namespace: dict[str, Any], **settings: Any
    ) -> FlowMeta:
        cls = super().__new__(metacls, name, bases, dict(namespace))
        if bases:                                   # not the ``Flow`` base class itself
            cls.graph = _compile(cls, namespace, settings)  # type: ignore[attr-defined]
        return cls

    def __init__(cls, name: str, bases: tuple[type, ...], namespace: dict[str, Any],
                 **settings: Any) -> None:
        super().__init__(name, bases, namespace)


def _id(target: Step | str | _Stay) -> str | _Stay:
    if isinstance(target, Step):
        if not target.id:
            raise GraphBuildError(f"{target!r} is not assigned to an attribute of the flow")
        return target.id
    return target


def _compile(cls: type, namespace: dict[str, Any], settings: dict[str, Any]) -> Graph:
    unknown = set(settings) - _BUILDER_SETTINGS - {"name"}
    if unknown:
        raise TypeError(f"unknown flow setting(s): {', '.join(sorted(unknown))}")
    items = list(namespace.items())
    steps = [(k, v) for k, v in items if isinstance(v, Step) and v.id == k]
    if not steps:
        raise GraphBuildError(f"flow {cls.__name__} declares no steps")
    entry = namespace.get("entry")
    first = _id(entry) if isinstance(entry, Step) else steps[0][1].id
    builder = GraphBuilder(settings.pop("name", _snake(cls.__name__)), entry=str(first),
                           **settings)

    for key, value in items:
        if isinstance(value, SlotDeclaration) and value.key == key:
            if value.kind == "enum":
                builder.slots(Slot.enum(key, *value.args, **value.options))
            else:
                builder.slots(getattr(Slot, value.kind)(key, *value.args, **value.options))
    constants = {k: v.value for k, v in items if isinstance(v, Constant) and v.key == k}
    if constants:
        builder.constants(**constants)

    for key, step in steps:
        options = {**step.options, **getattr(step, "builder_options", dict)()}
        if step.kind == "ask":
            handle = builder.ask(key, step.text, **options)
        elif step.kind == "say":
            handle = builder.say(key, step.text, **options)
        elif step.kind == "decide":
            handle = builder.decide(key, **options)
        elif step.kind == "terminal":
            handle = builder.terminal(key, **options)
        else:
            handle = builder.return_(key, **options)
        for target, when, route in step.routes:
            handle.go(str(_id(target)), when, **route)
        if step.fallback is not None:
            handle.otherwise(str(_id(step.fallback)))

    for key, rule in ((k, v) for k, v in items if isinstance(v, Interrupt)):
        scope = Scope(exclude_nodes=[str(_id(s)) for s in rule.skip_steps],
                      exclude_tags=rule.skip_tags,
                      require_slots=[s.key if isinstance(s, SlotDeclaration) else s
                                     for s in rule.needs])
        builder.interceptor(key, when=rule.when, to=STAY if rule.to is STAY else _id(rule.to),
                            scope=scope, priority=rule.priority, once=rule.once,
                            return_to=rule.return_to, max_depth=rule.depth,
                            end_reason=rule.end_reason)

    for _, value in items:
        hook_name = getattr(value, "__orpheus_hook__", None)
        if hook_name:
            function = value.__func__ if isinstance(value, staticmethod) else value
            builder.functions.hook(function.__name__)(function)
            builder.hooks(**{hook_name: function.__name__})

    outcomes = namespace.get("outcomes")
    if outcomes:
        builder.outcomes(outcomes, namespace.get("default_outcome"))
    return builder.freeze()


class Flow(metaclass=FlowMeta):
    """Base class of a conversation flow. See the module docstring for a full example.

    Class keywords: ``name``, ``version`` and the other :class:`GraphBuilder` settings. Class
    attributes with special meaning: ``entry`` (a step; default the first), ``outcomes`` (a
    mapping of end-reason patterns to labels) and ``default_outcome``.
    """

    graph: Graph

    @classmethod
    def call(cls, session_id: str, **context: Any) -> Any:
        """Start a conversation as an :class:`orpheus_graph.host.Dialogue`.

        Keyword arguments become the session context (``{name}`` placeholders and so on).
        """
        from orpheus_graph.host.dialogue import Dialogue

        return Dialogue(cls.graph, session_id, context=context)
