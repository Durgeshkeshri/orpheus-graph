"""Replay: feed a recorded event log back through a graph.

Against the same graph version it must reproduce the recorded decisions, and reports the first
step that differs. Against a newer graph it shows where the paths diverge.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orpheus_graph.errors import LoadError
from orpheus_graph.graph.model import Graph
from orpheus_graph.host.eventlog import EventLog
from orpheus_graph.protocols import Renderer, Resolver
from orpheus_graph.renderers.xml import XmlRenderer
from orpheus_graph.runtime.engine import Engine
from orpheus_graph.runtime.events import event_from_dict
from orpheus_graph.runtime.result import StepResult
from orpheus_graph.testing.simulator import LenientResolver


@dataclass
class Difference:
    step: int
    what: str
    recorded: Any
    replayed: Any

    def __str__(self) -> str:
        return (f"step {self.step}: {self.what} was {self.recorded!r} when recorded, "
                f"now {self.replayed!r}")


@dataclass
class ReplayReport:
    steps: int = 0
    differences: list[Difference] = field(default_factory=list)
    final: StepResult | None = None

    @property
    def ok(self) -> bool:
        return not self.differences

    @property
    def first_difference(self) -> Difference | None:
        return self.differences[0] if self.differences else None

    def __str__(self) -> str:
        if self.ok:
            return f"replay matched all {self.steps} steps"
        return "replay differs at " + str(self.differences[0])


def _compare(step: int, recorded: Mapping[str, Any], result: StepResult) -> Difference | None:
    trace = result.trace
    replayed = {
        "status": result.status.value,
        "node": result.node,
        "slot_writes": [list(w) for w in trace.slot_writes],
        "transitions": list(trace.transitions),
    }
    for key, value in replayed.items():
        if key in recorded and _plain(recorded[key]) != _plain(value):
            return Difference(step, key, recorded[key], value)
    return None


def _plain(value: Any) -> Any:
    return [_plain(v) for v in value] if isinstance(value, list | tuple) else value


def replay(
    graph: Graph,
    log: EventLog | str | Path,
    resolvers: Resolver | None = None,
    renderer: Renderer | None = None,
    services: Mapping[str, Any] | None = None,
    stop_at_first: bool = True,
) -> ReplayReport:
    """Replay a log. Each step's slot writes and transitions are compared with the recording."""
    event_log = log if isinstance(log, EventLog) else EventLog(log)
    engine = Engine(
        graph, renderer=renderer or XmlRenderer(),
        resolvers=resolvers or LenientResolver(graph), services=services)
    report = ReplayReport()
    session = None
    for entry in event_log.entries():
        if entry["kind"] == "start":
            recorded_graph = tuple(entry.get("graph", ()))
            if recorded_graph and recorded_graph != graph.key:
                report.differences.append(Difference(
                    0, "graph", list(recorded_graph), list(graph.key)))
                if stop_at_first:
                    return report
            result = engine.start(entry["session_id"], entry.get("context"), entry.get("slots"),
                                  now=entry["now"])
        elif entry["kind"] == "event":
            if session is None:
                raise LoadError("the event log has an event before its start entry")
            result = engine.step(session, event_from_dict(entry["event"]), now=entry["now"])
        else:
            raise LoadError(f"unknown event log entry kind {entry['kind']!r}")
        session = result.session
        report.steps += 1
        report.final = result
        difference = _compare(report.steps, entry.get("result", {}), result)
        if difference is not None:
            report.differences.append(difference)
            if stop_at_first:
                break
    return report
