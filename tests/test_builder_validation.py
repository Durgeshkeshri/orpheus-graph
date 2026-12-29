import json

import pytest

import orpheus_graph as orp
from orpheus_graph import C, K, S
from tests.conftest import make_booking_builder


def codes(builder_or_graph):
    return builder_or_graph.validate().codes()


def test_booking_graph_is_valid(booking):
    report = booking.validate()
    assert report.ok, report.summary()
    assert booking.name == "booking" and booking.entry == "greeting"


def test_graph_is_immutable(booking):
    with pytest.raises(AttributeError):
        booking.entry = "x"  # type: ignore[misc]
    with pytest.raises(TypeError):
        booking.nodes["x"] = None  # type: ignore[index]


def test_duplicate_declarations_raise():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n"))
    with pytest.raises(orp.GraphBuildError):
        builder.slots(orp.Slot.int("n"))
    builder.say("a", speech="hi").go("end")
    with pytest.raises(orp.GraphBuildError):
        builder.say("a", speech="again")


def test_reserved_features_raise_or_fail_validation():
    builder = orp.GraphBuilder("g", entry="a")
    with pytest.raises(orp.ReservedFeatureError):
        builder.wait("w")
    with pytest.raises(orp.ReservedFeatureError):
        builder.subflow("s")
    builder.slots(orp.Slot.derived("big", inputs=["n"], function="f"), orp.Slot.int("n"))
    builder.say("a", speech="hi").go("end")
    builder.terminal("end")
    assert "reserved-feature" in codes(builder)


def test_unknown_node_option_is_a_clear_error():
    builder = orp.GraphBuilder("g", entry="a")
    with pytest.raises(TypeError, match="unexpected option"):
        builder.say("a", speech="x", wait_for_speach=True)


def test_content_given_twice_is_refused():
    builder = orp.GraphBuilder("g", entry="a")
    with pytest.raises(orp.GraphBuildError):
        builder.say("a", speech="x", content=orp.Content(speech="y"))


def test_freeze_refuses_errors_and_lists_them():
    builder = orp.GraphBuilder("g", entry="a")
    builder.say("a", speech="hi").go("missing")
    with pytest.raises(orp.GraphValidationError) as info:
        builder.freeze()
    assert "edge-target-missing" in {f.code for f in info.value.report.errors}
    assert "no-terminal" in info.value.report.codes()


@pytest.mark.parametrize("mutate,code", [
    (lambda b: b.say("x", speech="s").go("nowhere"), "edge-target-missing"),
    (lambda b: b.say("x", speech="s"), "dead-end"),
    (lambda b: b.ask("x", speech="s", slots=["ghost"]).go("end"), "slot-missing"),
    (lambda b: b.ask("x", speech="s", slots=["n"]).go("end", when=S("ghost") > 1), "slot-missing"),
    (lambda b: b.ask("x", speech="s", slots=["n"]).go("end", when=S("n") > K("nope")),
     "constant-missing"),
    (lambda b: b.ask("x", speech="s", slots=["n"], retries_exhausted=orp.Goto("zzz")).go("end"),
     "target-missing"),
    (lambda b: b.ask("x", speech="s", slots=["n"], retries_exhausted=orp.Proceed()).go("end"),
     "proceed-without-otherwise"),
    (lambda b: b.say("x", speech="s", max_retries=1).go("end"), "field-not-applicable"),
    (lambda b: b.say("x", speech="s").go("end", direct_only=True), "field-not-applicable"),
    (lambda b: b.ask("x", speech="s", wait_for_speech=True, slots=["n"]).go("end"),
     "field-not-applicable"),
    (lambda b: b.ask("x", slots=["n"]).go("end"), "no-content"),
    (lambda b: b.say("Bad-Id", speech="s").go("end"), "bad-id"),
    (lambda b: b.say("x", speech="{@gone}").go("end"), "fragment-missing"),
    (lambda b: b.say("x", speech="s").go("x"), "busy-cycle"),
    (lambda b: b.interceptor("i", when=S("n").is_(1), to="ghost"), "target-missing"),
    (lambda b: b.interceptor("i", when=C.py("f"), to="end"), "function-missing"),
    (lambda b: b.ask("x", speech="s", slots=["n"]).go("end", when=S("n").matches("(a+)+")),
     "bad-condition"),
    (lambda b: b.ask("x", speech="s", slots=["n"]).go("end", when=S("flag") == 1), "bad-comparison"),
])
def test_validator_finds_problem(mutate, code):
    builder = orp.GraphBuilder("g", entry="start")
    builder.slots(orp.Slot.int("n"), orp.Slot.bool("flag"))
    builder.say("start", speech="hello").go("x")
    mutate(builder)
    builder.terminal("end")
    found = builder.validate().codes()
    assert code in found, found


def test_bool_slot_compared_to_int_and_enum_choice_checked():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.bool("flag"), orp.Slot.enum("seat", ["indoor", "terrace"]),
                  orp.Slot.int("n"))
    builder.ask("a", speech="s", slots=["flag", "seat", "n"]) \
        .go("end", when=S("flag") == 1) \
        .go("end", when=S("seat") == "roof") \
        .go("end", when=S("n") == "five")
    builder.terminal("end")
    found = [f for f in builder.validate().errors if f.code == "bad-comparison"]
    assert len(found) == 3


def test_unreachable_and_unused_warnings():
    builder = make_booking_builder()
    builder.slots(orp.Slot.str("extra"))
    builder.say("island", speech="nobody comes here").go("end")
    report = builder.validate()
    assert "unreachable" in report.codes() and "slot-unused" in report.codes()
    assert report.ok  # warnings do not block


def test_busy_cycle_and_no_exit():
    builder = orp.GraphBuilder("g", entry="a")
    builder.decide("a").go("b")
    builder.decide("b").go("a")
    builder.terminal("end")
    assert "busy-cycle" in codes(builder)

    trap = orp.GraphBuilder("g", entry="a")
    trap.slots(orp.Slot.int("n"))
    trap.ask("a", speech="s", slots=["n"], when_prefilled="ask").go("a")
    trap.terminal("end")
    found = trap.validate().codes()
    assert "no-exit" in found and "no-terminal" in found


def test_sticky_loop_warning():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n"))
    builder.ask("a", speech="s", slots=["n"]).go("a", when=S("n") < 3).go("end")
    builder.terminal("end")
    assert "sticky-loop" in codes(builder)


def test_interceptor_checks():
    builder = make_booking_builder()
    builder.interceptor("never", when=C.always(), to="end")
    builder.interceptor("opaque", when=C.py("f"), to="end")
    builder.interceptor("nowhere", when=S("can_talk").is_(False), to="end",
                        scope=orp.Scope(exclude_nodes=list(builder.build().nodes)))
    builder.functions.condition("f")(lambda view: True)
    found = builder.validate().codes()
    assert {"interceptor-never-fires", "opaque-without-reads", "interceptor-no-scope"} <= found


def test_negation_warning_and_context_info():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n"))
    builder.ask("a", speech="s", slots=["n"]).go("end")
    builder.terminal("end")
    builder.interceptor("i", when=C.not_(S("n") > 8), to="end")
    builder.interceptor("j", when=S("n") > 1, to="end")
    assert "negation-on-empty" in codes(builder)


def test_outcome_unmatched_warning():
    builder = make_booking_builder()
    builder.outcomes({"completed": "Booked"})
    unmatched = [f for f in builder.validate().warnings if f.code == "outcome-unmatched"]
    assert {f.location for f in unmatched} >= {"end_reason wrong_person"}


def test_registry_content_rules():
    registry = orp.ContentRegistry()
    registry.fragment("bye", "Goodbye.")
    registry.node("a", speech="Hello. {@bye}")
    registry.node("ghost", speech="x")
    builder = orp.GraphBuilder("g", entry="a", content=registry)
    builder.say("a").go("end")
    builder.terminal("end")
    graph = builder.freeze()
    assert graph.content_for("a").speech == "Hello. Goodbye."
    assert "content-orphan" in graph.validate().codes()

    both = orp.ContentRegistry().node("a", speech="x")
    clash = orp.GraphBuilder("g", entry="a", content=both)
    clash.say("a", speech="y").go("end")
    clash.terminal("end")
    assert "content-twice" in clash.validate().codes()


def test_fragment_cycle():
    registry = orp.ContentRegistry().fragment("a", "{@b}").fragment("b", "{@a}")
    builder = orp.GraphBuilder("g", entry="x", content=registry)
    builder.say("x", speech="{@a}").go("end")
    builder.terminal("end")
    assert "fragment-cycle" in codes(builder)


def test_placeholders_checked_against_resolvers(booking):
    assert "placeholder-unresolved" in booking.validate(resolvers={"name"}).codes()
    assert booking.validate(resolvers={"name", "date", "callback_time"}).ok
    assert "placeholder-unresolved" not in booking.validate(
        resolvers={"name", "date", "callback_time"}).codes()


def test_round_trip_dict_json(booking):
    data = booking.to_dict()
    again = json.loads(json.dumps(data))
    rebuilt = orp.Graph.from_dict(again)
    assert rebuilt.to_dict() == data
    assert rebuilt.nodes.keys() == booking.nodes.keys()


def test_from_dict_rejects_unknown_keys_and_shapes():
    base = {"name": "g", "version": "1", "entry": "a",
            "nodes": {"a": {"kind": "terminal"}}}
    assert orp.Graph.from_dict(base).entry == "a"
    with pytest.raises(orp.LoadError, match="unknown key"):
        orp.Graph.from_dict({**base, "nope": 1})
    with pytest.raises(orp.LoadError, match="unknown key"):
        orp.Graph.from_dict({**base, "nodes": {"a": {"kind": "terminal", "spech": "x"}}})
    with pytest.raises(orp.LoadError):
        orp.Graph.from_dict({"name": "g"})


def test_function_registry_is_local_and_complains():
    one, two = orp.FunctionRegistry(), orp.FunctionRegistry()
    one.normalizer("clean")(lambda raw: raw)
    assert one.has("normalizer", "clean") and not two.has("normalizer", "clean")
    assert one.has("normalizer", "to_int")
    with pytest.raises(orp.FunctionNotFoundError):
        two.get("normalizer", "clean")
    with pytest.raises(ValueError):
        one.register("normalizer", "clean", lambda raw: raw)
    merged = one.merged(two)
    assert merged.has("normalizer", "clean")


def test_slot_with_unregistered_function_fails():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.str("x", normalizer="missing", validators=["nope"]))
    builder.ask("a", speech="s", slots=["x"]).go("end")
    builder.terminal("end")
    errors = [f.message for f in builder.validate().errors if f.code == "function-missing"]
    assert len(errors) == 2


def test_outcome_map():
    outcomes = orp.OutcomeMap.from_mapping({"too_*": "Staff", "done": "Booked"}, default="Unknown")
    assert outcomes.resolve("too_large") == "Staff"
    assert outcomes.resolve("done") == "Booked"
    assert outcomes.resolve("other") == "Unknown"
    assert outcomes.resolve(None) == "Unknown"
    assert not outcomes.matches("other")
