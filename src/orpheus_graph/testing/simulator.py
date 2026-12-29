"""The simulator: run a graph with no model, no audio and no network.

A scenario is a list of ordinary events, the same objects a live host sends. The
simulator uses a :class:`FrozenClock` that it advances by a fixed amount per event, so runs are
repeatable. By default it answers each ``wait_for_speech`` node with ``SpeechCompleted`` itself;
scenarios that test interruptions turn that off with ``auto_speech=False``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orpheus_graph.errors import LoadError
from orpheus_graph.formats.files import read_data
from orpheus_graph.graph.content import placeholders
from orpheus_graph.graph.model import Graph
from orpheus_graph.protocols import Renderer, Resolver
from orpheus_graph.renderers.xml import XmlRenderer
from orpheus_graph.runtime.engine import Engine
from orpheus_graph.runtime.events import (
    Event,
    SlotBatch,
    SpeechCompleted,
    event_from_dict,
)
from orpheus_graph.runtime.result import StepResult
from orpheus_graph.runtime.session import Session, SessionView
from orpheus_graph.testing.clock import FrozenClock


class LenientResolver:
    """Fills any placeholder from a slot, else a context value, else ``<name>``.

    For simulation only: it never fails, so a scenario can run before the real resolvers exist.
    """

    def __init__(self, graph: Graph) -> None:
        texts: list[str] = []
        for content in graph.contents.values():
            texts.extend(content.texts())
        texts.extend(d.text for d in graph.directives)
        self._keys = {key for text in texts for key in placeholders(text)}

    def keys(self) -> set[str]:
        return set(self._keys)

    def resolve(self, key: str, session: SessionView) -> str:
        root = key.split(".")[0]
        if session.slot(root) is not None:
            return str(session.slot(root))
        if root in session.context:
            return str(session.context[root])
        return f"<{key}>"


@dataclass
class Run:
    """Everything that happened in one simulated session."""

    results: list[StepResult] = field(default_factory=list)
    sent: list[Event] = field(default_factory=list)
    unused: list[Event] = field(default_factory=list)

    @property
    def session(self) -> Session:
        return self.results[-1].session

    @property
    def path(self) -> list[str]:
        """Every node entered, in order."""
        return [node for node, _ in self.session.runtime.path]

    @property
    def outcome(self) -> str | None:
        return self.session.runtime.outcome

    @property
    def end_reason(self) -> str | None:
        return self.session.runtime.end_reason

    @property
    def ended(self) -> bool:
        return self.session.ended

    @property
    def slots(self) -> dict[str, Any]:
        return dict(self.session.slots)

    @property
    def prompts(self) -> list[str]:
        return [str(r.prompt) for r in self.results if r.prompt is not None and r.inject]

    @property
    def traces(self) -> list[Any]:
        return [r.trace for r in self.results]


class Simulator:
    """Runs scenarios against a graph."""

    def __init__(
        self,
        graph: Graph,
        context: Mapping[str, Any] | None = None,
        slots: Mapping[str, Any] | None = None,
        resolvers: Resolver | None = None,
        renderer: Renderer | None = None,
        services: Mapping[str, Any] | None = None,
        step_s: float = 1.0,
        auto_speech: bool = True,
    ) -> None:
        self.graph = graph
        self.context = dict(context or {})
        self.slots = dict(slots or {})
        self.step_s = step_s
        self.auto_speech = auto_speech
        self._engine_args: dict[str, Any] = {
            "renderer": renderer or XmlRenderer(),
            "resolvers": resolvers or LenientResolver(graph),
            "services": services,
        }

    def run(self, events: Iterable[Event], session_id: str = "simulation") -> Run:
        clock = FrozenClock()
        engine = Engine(self.graph, clock=clock, **self._engine_args)
        run = Run()
        run.results.append(engine.start(session_id, self.context, self.slots))
        self._finish_speech(engine, clock, run)
        for event in events:
            if run.ended:
                run.unused.append(event)
                continue
            clock.advance(self.step_s)
            run.sent.append(event)
            run.results.append(engine.step(run.session, event))
            self._finish_speech(engine, clock, run)
        return run

    def _finish_speech(self, engine: Engine, clock: FrozenClock, run: Run) -> None:
        while self.auto_speech and not run.ended and run.session.runtime.awaiting_speech:
            node = run.session.runtime.current_node
            assert node is not None
            clock.advance(self.step_s)
            event = SpeechCompleted(node)
            run.sent.append(event)
            run.results.append(engine.step(run.session, event))

    def check(self, scenario: Scenario) -> list[str]:
        """Run a scenario; return what differed from its expectations (empty means it passed)."""
        run = self.run(scenario.events)
        problems: list[str] = []
        expect = scenario.expect
        if "path" in expect and run.path != list(expect["path"]):
            problems.append(f"path was {run.path}, expected {list(expect['path'])}")
        if "outcome" in expect and run.outcome != expect["outcome"]:
            problems.append(f"outcome was {run.outcome!r}, expected {expect['outcome']!r}")
        if "end_reason" in expect and run.end_reason != expect["end_reason"]:
            problems.append(f"end_reason was {run.end_reason!r}, expected {expect['end_reason']!r}")
        if "node" in expect and run.session.node != expect["node"]:
            problems.append(f"ended at {run.session.node!r}, expected {expect['node']!r}")
        for name, value in dict(expect.get("slots", {})).items():
            if run.session.slots.get(name) != value:
                problems.append(f"slot {name} was {run.session.slots.get(name)!r}, "
                                f"expected {value!r}")
        return problems


@dataclass
class Scenario:
    """A named list of events and what should come of them."""

    name: str
    events: list[Event]
    expect: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Scenario:
        events: list[Event] = []
        for item in data.get("events", []):
            if "slots" in item and "type" not in item:
                events.append(SlotBatch.of(item["slots"]))
                continue
            try:
                events.append(event_from_dict(item))
            except (ValueError, TypeError) as exc:
                raise LoadError(f"scenario {data.get('name', '?')!r}: {exc}") from exc
        return cls(str(data.get("name", "scenario")), events, dict(data.get("expect", {})))


def load_scenarios(path: str | Path) -> list[Scenario]:
    """Read scenarios from a YAML or JSON file: a list, or ``{scenarios: [...]}``."""
    data = read_data(path)
    items = data.get("scenarios") if isinstance(data, Mapping) else data
    if not isinstance(items, list):
        raise LoadError(f"{str(path)!r} must hold a list of scenarios")
    return [Scenario.from_dict(item) for item in items]
