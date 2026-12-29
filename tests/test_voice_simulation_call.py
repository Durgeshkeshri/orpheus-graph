"""The voice simulation's call logic, run against scripted fake Live sessions (no network)."""

from __future__ import annotations

import asyncio
import importlib
from array import array
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import orpheus_graph as orp
from orpheus_graph.adapters.gemini_live import GeminiLiveAdapter
from orpheus_graph.host import GraphCatalog, Runner
from orpheus_graph.stores.memory import MemoryStore

pytest.importorskip("google.genai")
call_module = importlib.import_module("examples.04_voice_simulation.call")
scenario_module = importlib.import_module("examples.04_voice_simulation.scenario")

GRAPH = Path(__file__).resolve().parent.parent / "examples" / "03_table_booking" / "graph.yaml"
SCENARIOS = GRAPH.parent.parent / "04_voice_simulation" / "scenarios.json"
PCM = array("h", [100] * 240).tobytes()


class FakeSession:
    """Replays one scripted batch of messages per ``receive()``, then waits quietly."""

    def __init__(self, batches: list[list[Any]]) -> None:
        self.batches = batches
        self.sent: list[dict[str, Any]] = []

    async def receive(self) -> Any:
        await asyncio.sleep(0.01)                       # a real session waits for the other side
        if not self.batches:
            return
        for msg in self.batches.pop(0):
            yield msg

    async def send_realtime_input(self, **kwargs: Any) -> None:
        self.sent.append(kwargs)

    async def send_tool_response(self, **kwargs: Any) -> None:
        self.sent.append(kwargs)


def _message(*, data: bytes | None = None, calls: list[Any] | None = None, done: bool = False,
             text: str = "") -> Any:
    content = SimpleNamespace(
        turn_complete=done,
        output_transcription=SimpleNamespace(text=text) if text else None)
    tool_call = SimpleNamespace(function_calls=calls) if calls else None
    return SimpleNamespace(data=data, server_content=content, tool_call=tool_call)


def _tool_call(call_id: str, **args: Any) -> Any:
    return SimpleNamespace(id=call_id, name="update_slots", args=args)


def _call(agent: FakeSession, customer: FakeSession, scenario: Any, max_seconds: float = 5):
    graph = orp.load(GRAPH)
    runner = Runner(GraphCatalog([graph]),
                    {"renderer": orp.renderers.XmlRenderer(),
                     "resolvers": orp.ResolverRegistry.infer(graph)},
                    store=MemoryStore())
    adapter = GeminiLiveAdapter(runner, graph.name)
    return call_module.VoiceCall(runner, adapter, "s1", scenario, agent, customer, max_seconds)


def test_scenarios_load_with_their_twist() -> None:
    scenarios = scenario_module.load_scenarios(SCENARIOS)
    assert set(scenarios) == {"cooperative", "changes_mind"}
    assert scenarios["cooperative"].twist is None
    assert scenarios["changes_mind"].twist.when_node == "pick_date"
    assert "Facts you know: name: Asha" in scenarios["cooperative"].customer_prompt()


def test_a_wrong_person_call_runs_to_its_end() -> None:
    scenario = scenario_module.load_scenarios(SCENARIOS)["cooperative"]
    agent = FakeSession([
        [_message(calls=[_tool_call("c1", is_right_person=False)])],
        [_message(data=PCM, text="Sorry to have troubled you.", done=True)],
    ])
    customer = FakeSession([[_message(data=PCM, text="No, wrong number.", done=True)]])

    transcript = asyncio.run(_call(agent, customer, scenario).run())

    notes = [line["text"] for line in transcript.lines if line["kind"] == "note"]
    assert notes[0].startswith("start at node greeting")
    assert any("tool {'is_right_person': False}" in note for note in notes)
    assert "call ended: Wrong Person (wrong_person)" in notes
    speakers = {line["role"] for line in transcript.lines if line["kind"] == "speech"}
    assert speakers == {"agent", "customer"}
    assert "function_responses" in str(agent.sent)                 # the tool call was answered
    assert any("audio" in sent for sent in customer.sent)          # agent audio reached the customer


def test_the_twist_is_sent_once_when_the_flow_reaches_its_node() -> None:
    scenario = scenario_module.load_scenarios(SCENARIOS)["changes_mind"]
    agent = FakeSession([
        [_message(calls=[_tool_call("c1", is_right_person=True)])],
        [_message(calls=[_tool_call("c2", party_size=3)])],
        [_message(calls=[_tool_call("c3", party_size=3)])],     # a repeat must not send it twice
    ])
    call = _call(agent, FakeSession([]), scenario, max_seconds=0.5)

    transcript = asyncio.run(call.run())

    twists = [sent["text"] for sent in call.customer.sent if "text" in sent]
    assert len(twists) == 1 and twists[0].startswith("(Private note to you)")
    assert any(line["role"] == "director" for line in transcript.lines)


def test_a_call_that_never_ends_is_stopped_by_the_time_limit() -> None:
    scenario = scenario_module.load_scenarios(SCENARIOS)["cooperative"]
    transcript = asyncio.run(_call(FakeSession([]), FakeSession([]), scenario, 0.2).run())
    assert any("stopped after 0.2s" in line["text"] for line in transcript.lines)
