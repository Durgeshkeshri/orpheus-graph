import json

import pytest

import orpheus_graph as orp
from orpheus_graph.cli import main
from orpheus_graph.testing import (
    Coverage,
    FrozenClock,
    Scenario,
    Simulator,
    check_golden,
    load_scenarios,
    replay,
)

HAPPY = [orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("party_size", 6),
         orp.SlotUpdate("date", "2026-03-04")]


def test_simulator_runs_a_scenario_with_no_model(booking):
    sim = Simulator(booking, context={"name": "Asha"})
    run = sim.run([orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("party_size", 12)])
    # the large-group answer was given while asked, so the goodbye plays and the call ends
    assert run.outcome == "Handed To Staff" and run.ended
    assert run.path == ["greeting", "intro", "party_size", "large_group", "to_staff"]
    assert run.end_reason == "too_large_for_phone"
    assert any(isinstance(e, orp.SpeechCompleted) for e in run.sent)   # sent for us
    assert "Asha" in run.prompts[0]


def test_simulator_is_repeatable_and_leaves_extra_events_unused(booking):
    sim = Simulator(booking, context={"name": "Asha"})
    first, second = sim.run(HAPPY), sim.run(HAPPY)
    assert [t.to_dict() for t in first.traces] == [t.to_dict() for t in second.traces]
    extra = sim.run([*HAPPY, orp.UserTurn("hello?")])
    assert extra.ended and extra.unused == [orp.UserTurn("hello?")]
    assert extra.outcome == "Booked" and extra.slots["party_size"] == 6


def test_simulator_can_test_interruptions_by_turning_auto_speech_off(booking):
    sim = Simulator(booking, context={"name": "A"}, auto_speech=False)
    run = sim.run([orp.SlotUpdate("is_right_person", False)])
    assert not run.ended and run.session.node == "wrong_person"
    done = sim.run([orp.SlotUpdate("is_right_person", False), orp.SpeechCompleted("wrong_person")])
    assert done.ended and done.outcome == "Wrong Person"


def test_lenient_resolver_never_fails(booking):
    run = Simulator(booking).run([orp.SlotUpdate("is_right_person", True)])
    assert "&lt;name&gt;" in run.prompts[0]      # XML-escaped placeholder text


def test_scenarios_check_expectations(booking):
    sim = Simulator(booking, context={"name": "A"})
    good = Scenario("happy", HAPPY, {"outcome": "Booked", "end_reason": "completed",
                                     "slots": {"party_size": 6}, "node": "end",
                                     "path": ["greeting", "intro", "party_size", "pick_date",
                                              "confirmed", "end"]})
    assert sim.check(good) == []
    bad = Scenario("wrong", HAPPY, {"outcome": "Dropped", "end_reason": "x", "node": "greeting",
                                    "path": ["greeting"], "slots": {"party_size": 9}})
    assert len(sim.check(bad)) == 5


def test_scenario_files(booking, tmp_path):
    (tmp_path / "s.yaml").write_text("""
scenarios:
  - name: happy
    events:
      - {slots: {is_right_person: true, party_size: 6}}
      - {type: SlotUpdate, name: date, value: "2026-03-04"}
    expect: {outcome: Booked}
  - name: wrong
    events: [{type: SlotUpdate, name: is_right_person, value: false}]
    expect: {outcome: Wrong Person}
""")
    scenarios = load_scenarios(tmp_path / "s.yaml")
    sim = Simulator(booking)
    assert [sim.check(s) for s in scenarios] == [[], []]
    (tmp_path / "bad.json").write_text('[{"name": "x", "events": [{"type": "Nope"}]}]')
    with pytest.raises(orp.LoadError, match="unknown event type"):
        load_scenarios(tmp_path / "bad.json")
    (tmp_path / "bad2.json").write_text('{"a": 1}')
    with pytest.raises(orp.LoadError, match="list of scenarios"):
        load_scenarios(tmp_path / "bad2.json")


def test_coverage_reports_what_no_scenario_reaches(booking):
    sim = Simulator(booking, context={"name": "A"})
    coverage = Coverage(booking)
    coverage.add(sim.run(HAPPY))
    report = coverage.report()
    assert "wrong_person" in report.nodes_missed and "callback_ask" in report.nodes_missed
    assert "greeting→wrong_person" in report.edges_missed
    assert report.interceptors_missed == ["busy"] and not report.ok() and 0 < report.ratio < 1
    coverage.add(sim.run([orp.SlotUpdate("is_right_person", False)]))
    coverage.add(sim.run([orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("can_talk", False),
                          orp.SlotUpdate("callback_time", "5pm")]))
    coverage.add(sim.run([orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("party_size", 12),
                          orp.SlotUpdate("party_size", 12)]))
    coverage.add(sim.run([orp.SlotUpdate("is_right_person", True)] + [orp.UserTurn()] * 3))
    final = coverage.report()
    assert final.interceptors_missed == [] and final.ratio > 0.9
    assert "coverage" in str(final) and final.ok(0.5)


def test_golden_traces_detect_a_changed_path(booking, tmp_path):
    sim = Simulator(booking, context={"name": "A"})
    golden = tmp_path / "golden" / "happy.json"
    check_golden(sim.run(HAPPY), golden)                      # written the first time
    assert json.loads(golden.read_text())["outcome"] == "Booked"
    check_golden(sim.run(HAPPY), golden)                      # same path: passes
    with pytest.raises(AssertionError, match="path"):
        check_golden(sim.run([orp.SlotUpdate("is_right_person", False)]), golden)
    check_golden(sim.run([orp.SlotUpdate("is_right_person", False)]), golden, update=True)
    assert json.loads(golden.read_text())["outcome"] == "Wrong Person"


def test_replay_reproduces_a_recorded_session_and_spots_a_changed_graph(booking, tmp_path):
    log = orp.host.EventLog(tmp_path / "c.jsonl")
    resolvers = orp.ResolverRegistry().context("name").slot("date").slot("callback_time")
    runner = orp.host.Runner(orp.host.GraphCatalog([booking]),
                             {"renderer": orp.renderers.XmlRenderer(), "resolvers": resolvers},
                             clock=FrozenClock(), event_log=log)
    runner.start("booking", "c", context={"name": "A"})
    for event in HAPPY:
        runner.dispatch("c", event)
    report = replay(booking, log, resolvers=resolvers)
    assert report.ok and report.steps == 4 and "matched all 4 steps" in str(report)

    other = orp.GraphBuilder("booking", version="1.0.0", entry="greeting")
    other.constants(max_party=4)
    for slot in booking.slots.values():
        other.slots(slot)
    for node in booking.nodes.values():
        other.add_node(node)
    other.outcomes({"completed": "Booked"})
    new_graph = other.freeze()
    diverged = replay(new_graph, log, resolvers=resolvers)
    assert not diverged.ok and diverged.first_difference.step == 3
    assert "transitions" in str(diverged) or "node" in str(diverged)

    (tmp_path / "bad.jsonl").write_text('{"kind": "event", "now": 1, "event": {"type": "UserTurn"}}\n')
    with pytest.raises(orp.LoadError, match="before its start"):
        replay(booking, tmp_path / "bad.jsonl", resolvers=resolvers)


def test_tool_schema_is_generated_from_the_slots(booking):
    tool = orp.tool_schemas.slot_tool(booking)
    props = tool["parameters"]["properties"]
    assert tool["name"] == "report_slots" and set(props) == set(booking.slots)
    assert props["party_size"]["type"] == "INTEGER" and "range 1..40" in props["party_size"]["description"]
    assert props["date"]["type"] == "STRING" and "YYYY-MM-DD" in props["date"]["description"]
    assert props["can_talk"]["type"] == "BOOLEAN"
    seating = orp.GraphBuilder("g", entry="a")
    seating.slots(orp.Slot.enum("seating", ["indoor", "terrace"]), orp.Slot.list("allergies"))
    seating.ask("a", speech="x", slots=["seating"]).go("z")
    seating.terminal("z")
    schema = orp.tool_schemas.slot_tool(seating.freeze())["parameters"]["properties"]
    assert schema["seating"]["enum"] == ["indoor", "terrace"] and schema["allergies"]["type"] == "ARRAY"
    with pytest.raises(orp.ReservedFeatureError):
        orp.tool_schemas.slot_tool(booking, "openai")


def test_batch_from_tool_args_keeps_the_event_id():
    batch = orp.tool_schemas.batch_from_args({"party_size": 6, "date": None, "x": "y"}, "call-9")
    assert [u.name for u in batch.updates] == ["party_size", "x"] and batch.event_id == "call-9"


def test_gemini_live_adapter_round_trip(booking):
    resolvers = orp.ResolverRegistry().context("name").slot("date").slot("callback_time")
    runner = orp.host.Runner(orp.host.GraphCatalog([booking]),
                             {"renderer": orp.renderers.XmlRenderer(), "resolvers": resolvers},
                             clock=FrozenClock())
    adapter = orp.adapters.GeminiLiveAdapter(runner, "booking")
    config = adapter.config(booking, persona="You are Sam.")
    assert config["system_instruction"].startswith("You are Sam.")
    assert "active_node" in config["system_instruction"]
    assert config["tools"][0]["function_declarations"][0]["name"] == "report_slots"
    first = adapter.open("c", {"name": "Asha"})
    assert "Asha" in str(first.prompt)
    reply = adapter.on_tool_call("c", "call-1", {"is_right_person": True})
    assert "now at party_size" in reply["result"] and "How many people" in reply["next_instruction"]
    assert not reply["ended"]
    again = adapter.on_tool_call("c", "call-1", {"is_right_person": True})     # redelivery
    assert again["result"] == reply["result"] and "next_instruction" not in again
    assert adapter.on_user_turn("c").session.runtime.attempts == 1
    assert adapter.on_interrupted("c", "party_size").status is orp.StepStatus.WAITING
    assert adapter.on_reconnect("c").inject
    assert adapter.on_disconnect("c").session.ended


# ---- the command line ---------------------------------------------------------------------


@pytest.fixture
def files(booking, tmp_path):
    orp.formats.dump(booking, tmp_path / "flow.yaml")
    (tmp_path / "s.yaml").write_text("""
- name: happy
  events: [{slots: {is_right_person: true, party_size: 6, date: "2026-03-04"}}]
  expect: {outcome: Booked}
""")
    return tmp_path


def test_cli_validate(files, capsys):
    assert main(["validate", str(files / "flow.yaml")]) == 0
    assert "0 error(s)" in capsys.readouterr().out
    broken = files / "broken.json"
    broken.write_text(json.dumps({"name": "g", "version": "1", "entry": "a",
                                  "nodes": {"a": {"kind": "say", "speech": "x",
                                                  "edges": [{"to": "nowhere"}]}}}))
    assert main(["validate", str(broken), "--json"]) == 1
    codes = {f["code"] for f in json.loads(capsys.readouterr().out)}
    assert "edge-target-missing" in codes


def test_cli_viz_simulate_and_export(files, capsys):
    assert main(["viz", str(files / "flow.yaml")]) == 0
    assert capsys.readouterr().out.startswith("flowchart TD")
    assert main(["simulate", str(files / "flow.yaml"), "--scenario", str(files / "s.yaml")]) == 0
    assert "ok   happy" in capsys.readouterr().out
    assert main(["simulate", str(files / "flow.yaml"), "--scenario", str(files / "s.yaml"),
                 "--min-coverage", "0.99"]) == 1
    (files / "s2.yaml").write_text("- {name: wrong, events: [], expect: {outcome: Booked}}")
    assert main(["simulate", str(files / "flow.yaml"), "--scenario", str(files / "s2.yaml")]) == 1
    assert "FAIL wrong" in capsys.readouterr().out
    assert main(["export-tools", str(files / "flow.yaml")]) == 0
    assert "report_slots" in capsys.readouterr().out


def test_cli_replay_and_errors(files, booking, capsys):
    log = orp.host.EventLog(files / "c.jsonl")
    runner = orp.host.Runner(
        orp.host.GraphCatalog([booking]),
        {"renderer": orp.renderers.XmlRenderer(),
         "resolvers": orp.ResolverRegistry().context("name").slot("date").slot("callback_time")},
        clock=FrozenClock(), event_log=log)
    runner.start("booking", "c", context={"name": "A"})
    runner.dispatch("c", orp.SlotUpdate("is_right_person", True))
    assert main(["replay", str(files / "c.jsonl"), "--graph", str(files / "flow.yaml")]) == 0
    assert "matched all 2 steps" in capsys.readouterr().out
    assert main(["validate", str(files / "missing.yaml")]) == 2
    assert "cannot read" in capsys.readouterr().err
    assert main(["validate", str(files / "flow.yaml"), "--functions", "nonsense"]) == 2
    assert main(["validate", str(files / "flow.yaml"), "--functions", "os:path"]) == 2


def test_cli_functions_flag_loads_a_registry_you_name(files, tmp_path, monkeypatch, capsys):
    (files / "mod_with_registry.py").write_text(
        "import orpheus_graph as orp\nregistry = orp.FunctionRegistry()\n"
        "registry.normalizer('clean')(lambda raw: raw)\n")
    monkeypatch.syspath_prepend(str(files))
    flow = files / "custom.json"
    flow.write_text(json.dumps({
        "name": "g", "version": "1", "entry": "a", "slots": {"n": {"type": "str", "normalizer": "clean"}},
        "nodes": {"a": {"kind": "ask", "speech": "n?", "slots": ["n"], "edges": [{"to": "z"}]},
                  "z": {"kind": "terminal"}}}))
    assert main(["validate", str(flow)]) == 1
    assert main(["validate", str(flow), "--functions", "mod_with_registry:registry"]) == 0
    capsys.readouterr()
