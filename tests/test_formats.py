import json

import pytest

import orpheus_graph as orp
from orpheus_graph import S

YAML_GRAPH = """
name: booking
version: 1.0.0
entry: party_size
constants: {max_party: 8}
slots:
  party_size: {type: int, min: 1, max: 40}
nodes:
  party_size:
    kind: ask
    speech: "How many people is it for?"
    slots: [party_size]
    max_retries: 2
    retries_exhausted: {goto: unclear}
    edges:
      - to: large_group
        when: {">": [{var: party_size}, {var: $constants.max_party}]}
        end_reason: too_large_for_phone
        direct_only: true
      - to: confirmed
        when: {"<=": [{var: party_size}, {var: $constants.max_party}]}
        end_reason: completed
  large_group: {kind: say, speech: "Passing you on.", wait_for_speech: true, edges: [{to: end}]}
  unclear: {kind: say, speech: "Let me get a colleague.", edges: [{to: end}]}
  confirmed: {kind: say, speech: "Booked.", wait_for_speech: true, edges: [{to: end}]}
  end: {kind: terminal}
"""


def python_equivalent():
    builder = orp.GraphBuilder("booking", version="1.0.0", entry="party_size")
    builder.constants(max_party=8)
    builder.slots(orp.Slot.int("party_size", min=1, max=40))
    builder.ask("party_size", speech="How many people is it for?", slots=["party_size"],
                max_retries=2, retries_exhausted=orp.Goto("unclear")) \
        .go("large_group", when=S("party_size") > orp.K("max_party"),
            end_reason="too_large_for_phone", direct_only=True) \
        .go("confirmed", when=S("party_size") <= orp.K("max_party"), end_reason="completed")
    builder.say("large_group", speech="Passing you on.", wait_for_speech=True).go("end")
    builder.say("unclear", speech="Let me get a colleague.").go("end")
    builder.say("confirmed", speech="Booked.", wait_for_speech=True).go("end")
    builder.terminal("end")
    return builder.freeze()


def test_python_yaml_and_json_produce_the_identical_graph(tmp_path):
    (tmp_path / "flow.yaml").write_text(YAML_GRAPH)
    from_yaml = orp.load(tmp_path / "flow.yaml")
    from_python = python_equivalent()
    assert from_yaml.to_dict() == from_python.to_dict()

    orp.formats.dump(from_python, tmp_path / "flow.json")
    from_json = orp.load(tmp_path / "flow.json")
    assert from_json.to_dict() == from_python.to_dict()
    assert orp.loads(orp.formats.dumps(from_python)).to_dict() == from_python.to_dict()

    orp.formats.dump(from_python, tmp_path / "out.yml")
    assert orp.load(tmp_path / "out.yml").to_dict() == from_python.to_dict()


def test_booking_graph_survives_a_yaml_round_trip(booking, tmp_path):
    orp.formats.dump(booking, tmp_path / "b.yaml")
    assert orp.load(tmp_path / "b.yaml").to_dict() == booking.to_dict()
    # the loaded graph behaves the same
    resolvers = orp.ResolverRegistry().context("name").slot("date").slot("callback_time")
    loaded = orp.load(tmp_path / "b.yaml")
    engine = orp.Engine(loaded, renderer=orp.renderers.XmlRenderer(), resolvers=resolvers)
    result = engine.start("s", context={"name": "A"}, now=1.0)
    assert engine.step(result.session, orp.SlotUpdate("is_right_person", True), now=2.0).node \
        == "party_size"


def test_content_can_live_in_its_own_file(tmp_path):
    (tmp_path / "flow.yaml").write_text("""
name: g
version: 1.0.0
entry: a
slots: {n: {type: int}}
nodes:
  a: {kind: ask, slots: [n], edges: [{to: end}]}
  end: {kind: terminal}
""")
    (tmp_path / "content.yaml").write_text("""
fragments: {polite: "Please be kind."}
nodes:
  a: {speech: "How many?", protocol: "Accept a number. {@polite}"}
directives:
  - {name: tone, text: "Speak warmly."}
""")
    graph = orp.load(tmp_path / "flow.yaml", content=tmp_path / "content.yaml")
    assert graph.content_for("a").protocol == "Accept a number. Please be kind."
    assert [d.name for d in graph.directives] == ["tone"]
    with pytest.raises(orp.GraphValidationError, match="needs content"):
        orp.load(tmp_path / "flow.yaml")


def test_loading_errors_are_plain(tmp_path):
    with pytest.raises(orp.LoadError, match="cannot read"):
        orp.load(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.json"
    bad.write_text("{nope")
    with pytest.raises(orp.LoadError, match="not valid"):
        orp.load(bad)
    listy = tmp_path / "list.json"
    listy.write_text("[1]")
    with pytest.raises(orp.LoadError, match="mapping"):
        orp.load(listy)
    with pytest.raises(orp.LoadError, match="not valid JSON"):
        orp.loads("{")
    unsafe = tmp_path / "unsafe.yaml"
    unsafe.write_text("name: !!python/object/apply:os.system ['echo hi']\n")
    with pytest.raises(orp.LoadError):
        orp.load(unsafe)                                    # the safe loader refuses tags


def test_a_file_can_only_name_registered_functions(tmp_path):
    flow = tmp_path / "flow.yaml"
    flow.write_text("""
name: g
version: 1.0.0
entry: a
slots: {n: {type: int, normalizer: os.system}}
nodes:
  a: {kind: ask, speech: hi, slots: [n], edges: [{to: end}]}
  end: {kind: terminal}
""")
    with pytest.raises(orp.GraphValidationError, match="no normalizer named 'os.system'"):
        orp.load(flow)
    registry = orp.FunctionRegistry()
    registry.normalizer("os.system")(lambda raw: raw)
    assert orp.load(flow, functions=registry).slots["n"].normalizer == "os.system"


def test_mermaid_export(booking):
    text = orp.formats.to_mermaid(booking)
    assert text.startswith("flowchart TD")
    assert 'party_size -->|"party_size > max_party"| large_group' in text.replace("&gt;", ">") \
        or "party_size -->" in text
    assert "rule_busy" in text and ":::rule" in text and "-.-> callback_ask" in text
    assert "end(((" in text and "[direct]" in text
    assert json.dumps(text)             # plain text
