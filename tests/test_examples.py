"""The shipped examples build, simulate and (for the YAML one) match the Python definition."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

import orpheus_graph as orp
from orpheus_graph.testing import Simulator, load_scenarios
from tests.conftest import make_booking_builder

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def _build(name: str) -> orp.Graph:
    module = importlib.import_module(f"examples.{name}.flow")
    flow = {"01_minimal": "Minimal", "02_support_triage": "SupportTriage"}[name]
    return getattr(module, flow).graph  # type: ignore[no-any-return]


def test_minimal_example() -> None:
    run = Simulator(_build("01_minimal")).run([orp.SlotUpdate("party_size", 6)])
    assert run.path == ["ask_size", "confirmed", "end"]
    assert run.end_reason == "completed"


@pytest.mark.parametrize(
    ("events", "path", "end_reason", "outcome"),
    [
        ([("product", "router"), ("severity", "low"), ("summary", "wifi drops")],
         ["greeting", "ask_product", "ask_severity", "ask_summary", "ticket", "done"],
         "ticket_created", "Ticket"),
        ([("product", "router"), ("severity", "critical")],
         ["greeting", "ask_product", "ask_severity", "escalate", "handoff"],
         "urgent_escalation", "Escalated"),
        ([("product", "router"), ("wants_human", True)],
         ["greeting", "ask_product", "ask_severity", "handoff"], "human_requested", "Escalated"),
    ],
)
def test_support_triage_example(events: list[tuple[str, object]], path: list[str],
                                end_reason: str, outcome: str) -> None:
    run = Simulator(_build("02_support_triage")).run([orp.SlotUpdate(*e) for e in events])
    assert run.path == path
    assert run.end_reason == end_reason
    assert run.outcome == outcome


def test_support_triage_retries_exhausted_escalate() -> None:
    run = Simulator(_build("02_support_triage")).run([orp.UserTurn("um"), orp.UserTurn("uh"),
                                                      orp.UserTurn("er")])
    assert run.path[-1] == "handoff"


def test_table_booking_yaml_matches_the_python_graph_and_passes_its_scenarios() -> None:
    graph = orp.load(EXAMPLES / "03_table_booking" / "graph.yaml")
    assert graph.to_dict() == make_booking_builder().freeze().to_dict()
    sim = Simulator(graph, context={"name": "Asha"})
    for scenario in load_scenarios(EXAMPLES / "03_table_booking" / "scenarios.yaml"):
        assert sim.check(scenario) == [], scenario.name


def test_table_booking_golden_trace() -> None:
    from orpheus_graph.testing import check_golden

    graph = orp.load(EXAMPLES / "03_table_booking" / "graph.yaml")
    run = Simulator(graph, context={"name": "Asha"}).run([
        orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("party_size", 4),
        orp.SlotUpdate("date", "2026-12-24"),
    ])
    check_golden(run, EXAMPLES / "03_table_booking" / "golden" / "happy_path.json")
