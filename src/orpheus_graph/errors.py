"""Exceptions raised by Orpheus.

Every exception derives from :class:`OrpheusError` and carries the node,
edge or slot it concerns as attributes, so a host can react without parsing the message.
"""

from __future__ import annotations

from typing import Any


class OrpheusError(Exception):
    """Base class of every Orpheus exception."""

    def __init__(
        self,
        message: str,
        *,
        node: str | None = None,
        edge: str | None = None,
        slot: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.node = node
        self.edge = edge
        self.slot = slot

    def __str__(self) -> str:
        where = [f"{label}={value}" for label, value in
                 (("node", self.node), ("edge", self.edge), ("slot", self.slot)) if value]
        return f"{self.message} ({', '.join(where)})" if where else self.message


class GraphBuildError(OrpheusError):
    """The builder was used incorrectly, for example a node id was declared twice."""


class GraphValidationError(OrpheusError):
    """``freeze()`` or ``validate()`` found errors. ``report`` holds every finding."""

    def __init__(self, message: str, report: Any) -> None:
        super().__init__(message)
        self.report = report


class FunctionNotFoundError(OrpheusError):
    """A graph names a function that the registry does not hold."""

    def __init__(self, kind: str, name: str) -> None:
        super().__init__(f"no {kind} named {name!r} is registered")
        self.kind = kind
        self.name = name


class ReservedFeatureError(OrpheusError):
    """A feature that is reserved in the schema but not built in this release was used."""


class ConditionError(OrpheusError):
    """A condition could not be evaluated."""

    def __init__(self, message: str, *, expr: Any = None, **where: str | None) -> None:
        super().__init__(message, **where)
        self.expr = expr


class HookError(OrpheusError):
    """A user hook raised, or tried to do something hooks may not do."""

    def __init__(self, message: str, *, hook: str, **where: str | None) -> None:
        super().__init__(message, **where)
        self.hook = hook


class StuckError(OrpheusError):
    """A node was ready, no edge matched and the node has no ``otherwise``."""


class HopLimitError(OrpheusError):
    """Automatic advancing exceeded ``max_hops`` in one step."""


class RetriesExhaustedError(OrpheusError):
    """An ask node ran out of retries and its policy is ``Fail()``."""


class PlaceholderError(OrpheusError):
    """A placeholder in content could not be resolved."""


class SessionError(OrpheusError):
    """A session could not be stepped, stored or restored."""


class ActionDeliveryError(OrpheusError):
    """The step was decided and saved, but a handler failed on some of its actions.

    ``result`` is the saved step; ``failures`` lists ``(action, exception)`` for each action a
    handler could not take. Retry those actions. Do not resend the event: a repeated
    ``event_id`` is a duplicate and returns no actions.
    """

    def __init__(self, message: str, result: Any, failures: list[tuple[Any, Exception]]) -> None:
        super().__init__(message)
        self.result = result
        self.failures = failures


class GraphMismatchError(SessionError):
    """A session was given to an engine built for a different graph name or version."""


class ConcurrencyError(SessionError):
    """A store refused a save because the stored ``step_seq`` is not the expected one."""


class LoadError(OrpheusError):
    """A graph or content file could not be read."""
