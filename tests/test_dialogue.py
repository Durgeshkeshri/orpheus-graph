"""The friendly layer: builder shortcuts, inferred resolvers and ``Dialogue``."""

from __future__ import annotations

import datetime

import pytest

import orpheus_graph as orp
from orpheus_graph import S
from orpheus_graph.testing import FrozenClock
from tests.conftest import make_booking_builder


def test_slot_shortcut_matches_the_explicit_constructors() -> None:
    builder = orp.GraphBuilder("g", entry="a")
    builder.slot("n", int, min=1, max=9).slot("when", datetime.date)
    builder.slot("level", ["low", "high"]).slot("phone_number", "phone")
    builder.ask("a", speech="?", slot="n").go("end")
    builder.terminal("end")
    slots = builder.freeze().slots
    assert slots["n"] == orp.Slot.int("n", min=1, max=9)
    assert slots["when"] == orp.Slot.date("when")
    assert slots["level"] == orp.Slot.enum("level", ["low", "high"])
    assert slots["phone_number"] == orp.Slot.phone("phone_number")


def test_slot_shortcut_rejects_an_unknown_type() -> None:
    with pytest.raises(orp.GraphBuildError, match="not a slot type"):
        orp.GraphBuilder("g", entry="a").slot("x", object)


def test_hook_decorator_registers_and_attaches_by_function_name() -> None:
    seen: list[str] = []
    builder = orp.GraphBuilder("g", entry="a")
    builder.say("a", speech="hi").go("end")
    builder.terminal("end")

    @builder.on("on_enter")
    def note_enter(ctx: orp.HookContext) -> None:
        seen.append(ctx.node_id)

    orp.Dialogue(builder.freeze(), "s")
    assert seen == ["a", "end"]
    assert note_enter.__name__ == "note_enter"


def test_infer_reads_slots_when_declared_and_context_otherwise() -> None:
    graph = make_booking_builder().freeze()
    resolvers = orp.ResolverRegistry.infer(graph)
    assert resolvers.keys() == {"name", "date", "callback_time"}
    dialogue = orp.Dialogue(graph, "s", context={"name": "Asha"})
    assert "Asha" in dialogue.prompt.text  # type: ignore[union-attr]


def test_infer_stays_strict_about_missing_context() -> None:
    with pytest.raises(orp.PlaceholderError, match="name"):
        orp.Dialogue(make_booking_builder().freeze(), "s")


def test_dialogue_runs_a_whole_call_without_touching_the_session() -> None:
    dialogue = orp.Dialogue(make_booking_builder().freeze(), "s", context={"name": "Asha"},
                            clock=FrozenClock(1000.0))
    assert dialogue.node == "greeting"
    dialogue.fill(is_right_person=True)
    assert dialogue.node == "party_size"
    result = dialogue.fill(party_size=4)
    assert result.status == orp.StepStatus.ADVANCED and dialogue.node == "pick_date"
    dialogue.fill(date="2026-12-24")
    assert dialogue.node == "confirmed" and not dialogue.ended
    dialogue.spoke()
    assert dialogue.ended and dialogue.outcome == "Booked"
    assert dialogue.end_reason == "completed"
    assert dialogue.slots["party_size"] == 4


def test_dialogue_fill_with_several_values_is_one_atomic_batch() -> None:
    dialogue = orp.Dialogue(make_booking_builder().freeze(), "s", context={"name": "A"},
                            clock=FrozenClock(1.0))
    dialogue.fill(is_right_person=True)
    dialogue.fill(party_size=4, date="2026-12-24")
    assert dialogue.node == "confirmed"


def test_a_failed_step_leaves_the_dialogue_unchanged() -> None:
    dialogue = orp.Dialogue(make_booking_builder().freeze(), "s", context={"name": "A"},
                            clock=FrozenClock(1.0))
    before = dialogue.session
    with pytest.raises(orp.SessionError):
        dialogue.send("not an event")  # type: ignore[arg-type]
    assert dialogue.session is before


def test_dialogue_can_resume_a_saved_session() -> None:
    graph = make_booking_builder().freeze()
    first = orp.Dialogue(graph, "s", context={"name": "A"}, clock=FrozenClock(1.0))
    first.fill(is_right_person=True)
    saved = orp.Session.from_dict(first.session.to_dict())
    second = orp.Dialogue.resume(graph, saved, clock=FrozenClock(2.0))
    assert second.node == "party_size"
    second.fill(party_size=2)
    assert second.node == "pick_date"
    with pytest.raises(orp.SessionError):
        orp.Dialogue(graph, "other", session=saved)


def test_dialogue_event_helpers() -> None:
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slot("n", int)
    ask = builder.ask("ask", speech="n?", slot="n", max_retries=1, retries_exhausted=orp.Proceed())
    ask.go("end", when=S("n").filled())
    ask.otherwise("end")
    builder.terminal("end")
    dialogue = orp.Dialogue(builder.freeze(), "s", clock=FrozenClock(1.0))
    assert dialogue.hear("um").status == orp.StepStatus.WAITING
    assert dialogue.silence(5.0).status in (orp.StepStatus.WAITING, orp.StepStatus.ADVANCED)
    dialogue.interrupted()
    dialogue.abort("hung_up")
    assert dialogue.ended
