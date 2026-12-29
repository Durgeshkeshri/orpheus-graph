"""The booking flow end to end, and the core state rules."""

import pytest

import orpheus_graph as orp
from orpheus_graph import S
from tests.conftest import make_engine


def start(engine, **context):
    return engine.start("call-1", context={"name": "Asha", **context}, now=100.0)


def walk(engine, result, *events, now=101.0):
    for index, event in enumerate(events):
        result = engine.step(result.session, event, now=now + index)
    return result


def test_start_enters_the_entry_node(engine):
    first = start(engine)
    assert first.node == "greeting"
    assert first.status is orp.StepStatus.ADVANCED
    assert first.step_seq == 1 and first.inject
    assert "Hello, am I speaking with Asha?" in str(first.prompt)
    assert isinstance(first.actions[0], orp.Speak)
    assert first.session.runtime.started_at == 100.0


def test_full_happy_path(engine):
    result = walk(
        engine, start(engine),
        orp.SlotUpdate("is_right_person", True),
        orp.SlotUpdate("party_size", 6),
        orp.SlotUpdate("date", "2026-03-04"),
    )
    assert result.node == "confirmed" and result.status is orp.StepStatus.ADVANCED
    assert "booked for 2026-03-04" in str(result.prompt)
    assert not result.session.ended

    result = engine.step(result.session, orp.SpeechCompleted("confirmed"), now=200.0)
    assert result.status is orp.StepStatus.TERMINAL
    assert result.outcome == "Booked" and result.end_reason == "completed"
    assert isinstance(result.actions[-1], orp.End)
    assert result.actions[-1].outcome == "Booked"
    assert result.session.runtime.path[-1][0] == "end"


def test_step_never_modifies_the_input_session(engine):
    first = start(engine)
    before = first.session.to_dict()
    result = engine.step(first.session, orp.SlotUpdate("is_right_person", True), now=101.0)
    assert first.session.to_dict() == before
    assert result.session is not first.session
    assert result.session.node == "party_size"


def test_a_step_that_raises_changes_nothing(booking_builder):
    boom = booking_builder.functions
    boom.hook("explode")(lambda ctx: 1 / 0)
    booking_builder.hooks(on_slot_filled="explode")
    engine = make_engine(booking_builder.freeze())
    first = start(engine)
    snapshot = first.session.to_dict()
    with pytest.raises(orp.HookError) as info:
        engine.step(first.session, orp.SlotUpdate("is_right_person", True), now=101.0)
    assert info.value.hook == "explode"
    assert first.session.to_dict() == snapshot


def test_ended_session_stays_ended(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", False),
                  orp.SpeechCompleted("wrong_person"))
    assert result.session.ended and result.outcome == "Wrong Person"
    again = engine.step(result.session, orp.SlotUpdate("party_size", 3), now=500.0)
    assert again.status is orp.StepStatus.TERMINAL and not again.actions
    assert again.session is result.session
    assert again.outcome == "Wrong Person"


def test_wait_for_speech_holds_until_completed(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", False))
    assert result.node == "wrong_person" and result.session.runtime.awaiting_speech
    ignored = engine.step(result.session, orp.SpeechCompleted("intro"), now=300.0)
    assert ignored.status is orp.StepStatus.WAITING and ignored.node == "wrong_person"
    assert not ignored.inject
    done = engine.step(ignored.session, orp.SpeechCompleted("wrong_person"), now=301.0)
    assert done.status is orp.StepStatus.TERMINAL
    assert done.end_reason == "wrong_person"


def test_say_nodes_are_joined_into_one_utterance(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", True))
    assert result.node == "party_size"
    assert result.prompt.segments == ("I'm calling about your table booking.",
                                      "How many people is it for?")
    assert "I'm calling about your table booking. How many people" in str(result.prompt)
    assert result.session.runtime.path == [("greeting", 1), ("intro", 2), ("party_size", 2)]


def test_volunteered_answers_skip_the_question(engine):
    result = walk(engine, start(engine), orp.SlotBatch([
        orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("party_size", 6)]))
    assert result.node == "pick_date"
    assert "How many people" not in str(result.prompt)
    assert [n for n, _ in result.session.runtime.path] == ["greeting", "intro", "party_size",
                                                           "pick_date"]


def test_direct_only_edge_asks_instead_of_acting_on_a_passing_mention(engine):
    result = walk(engine, start(engine), orp.SlotBatch([
        orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("party_size", 12)]))
    assert result.node == "party_size"          # asked, not turned away
    assert "party_size" not in result.session.slots
    assert any("direct_only" in why for _, _, why in result.trace.evaluated)

    answered = engine.step(result.session, orp.SlotUpdate("party_size", 12), now=400.0)
    assert answered.node == "large_group"
    assert answered.session.runtime.end_reason == "too_large_for_phone"

    final = engine.step(answered.session, orp.SpeechCompleted("large_group"), now=401.0)
    assert final.status is orp.StepStatus.TERMINAL
    assert final.end_reason == "too_large_for_phone"   # first reason stands
    assert final.outcome == "Handed To Staff"
    emitted = [a for a in final.actions if isinstance(a, orp.Emit)]
    assert emitted[0].name == "handoff" and emitted[0].payload == {"party_size": 12}


def test_rejection_retry_and_exhaustion(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", True))
    bad = engine.step(result.session, orp.SlotUpdate("party_size", 0), now=200.0)
    assert bad.status is orp.StepStatus.REJECTED
    assert "Please tell me the number." in bad.tool_response and "ask again" in bad.tool_response
    assert bad.inject and "Sorry, how many?" in str(bad.prompt)   # retry_speech
    assert bad.session.runtime.attempts == 1 and "party_size" not in bad.session.slots

    again = engine.step(bad.session, orp.SlotUpdate("party_size", "many"), now=201.0)
    assert again.session.runtime.attempts == 2 and again.node == "party_size"

    gave_up = engine.step(again.session, orp.UserTurn("um"), now=202.0)
    assert gave_up.node == "unclear" and gave_up.status is orp.StepStatus.ADVANCED
    assert gave_up.session.runtime.attempts == 0   # reset on leaving


def test_user_turn_counts_only_at_ask_nodes(engine):
    result = start(engine)
    turn = engine.step(result.session, orp.UserTurn("hello?"), now=101.0)
    assert turn.session.runtime.attempts == 1 and turn.inject
    wait = walk(engine, start(engine), orp.SlotUpdate("is_right_person", False))
    quiet = engine.step(wait.session, orp.UserTurn("hello"), now=300.0)
    assert quiet.session.runtime.attempts == 0 and quiet.status is orp.StepStatus.WAITING


def test_unknown_slot_is_rejected_and_explained(engine):
    result = engine.step(start(engine).session, orp.SlotUpdate("shoe_size", 9), now=101.0)
    assert result.status is orp.StepStatus.REJECTED
    assert "not a known slot" in result.tool_response


def test_accepted_value_for_another_slot_does_not_count_as_an_attempt(engine):
    result = engine.step(start(engine).session, orp.SlotUpdate("party_size", 4), now=101.0)
    assert result.status is orp.StepStatus.WAITING
    assert result.session.runtime.attempts == 0
    assert result.session.slots["party_size"] == 4
    assert result.node == "greeting"


def test_status_for_a_mixed_batch(engine):
    waiting = engine.step(start(engine).session, orp.SlotBatch([
        orp.SlotUpdate("party_size", 4), orp.SlotUpdate("date", "nope")]), now=101.0)
    assert waiting.status is orp.StepStatus.REJECTED       # nothing moved
    moved = engine.step(start(engine).session, orp.SlotBatch([
        orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("date", "nope")]), now=101.0)
    assert moved.status is orp.StepStatus.ADVANCED         # it moved, so ADVANCED
    assert "rejected: date" in moved.tool_response and "now at party_size" in moved.tool_response


def test_atomic_batch_order_does_not_matter(engine):
    updates = [orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("party_size", 6),
               orp.SlotUpdate("date", "2026-03-04")]
    forward = engine.step(start(engine).session, orp.SlotBatch(updates), now=101.0)
    backward = engine.step(start(engine).session, orp.SlotBatch(reversed(updates)), now=101.0)
    assert forward.node == backward.node == "confirmed"
    assert forward.session.slots == backward.session.slots


def test_duplicate_events_are_not_run_twice(engine):
    first = start(engine)
    once = engine.step(first.session, orp.SlotUpdate("is_right_person", True, event_id="t1"),
                       now=101.0)
    twice = engine.step(once.session, orp.SlotUpdate("is_right_person", True, event_id="t1"),
                        now=102.0)
    assert twice.duplicate and not twice.actions and not twice.inject
    assert twice.tool_response == once.tool_response and twice.status is once.status
    assert twice.session is once.session and twice.session.runtime.step_seq == 2


def test_only_the_last_64_event_ids_are_kept(engine):
    result = start(engine)
    for n in range(70):
        result = engine.step(result.session, orp.UserTurn(event_id=f"e{n}"), now=101.0 + n)
    ids = [e["id"] for e in result.session.runtime.recent_events]
    assert len(ids) == 64 and ids[0] == "e6" and ids[-1] == "e69"


def test_resumed_returns_the_resume_prompt(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", True))
    back = engine.step(result.session, orp.Resumed(), now=900.0)
    assert back.status is orp.StepStatus.WAITING and back.inject
    assert back.session.runtime.resume_count == 1 and back.node == "party_size"
    assert "<resume>" in str(back.prompt) and "is_right_person=True" in str(back.prompt)


def test_aborted_ends_at_once_without_speaking(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", True))
    hung_up = engine.step(result.session, orp.Aborted("caller_hung_up"), now=500.0)
    assert hung_up.status is orp.StepStatus.TERMINAL and hung_up.prompt is None
    assert hung_up.end_reason == "caller_hung_up" and hung_up.outcome == "Dropped"
    assert not any(isinstance(a, orp.Speak) for a in hung_up.actions)
    assert isinstance(hung_up.actions[-1], orp.End)


def test_aborted_keeps_a_reason_decided_earlier(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", True),
                  orp.SlotUpdate("can_talk", False))
    assert result.node == "callback_ask"
    hung_up = engine.step(result.session, orp.Aborted("caller_hung_up"), now=600.0)
    assert hung_up.end_reason == "callback_requested" and hung_up.outcome == "Callback"


def test_session_round_trips_and_continues_identically(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", True),
                  orp.SlotUpdate("party_size", 6))
    restored = orp.Session.from_dict(result.session.to_dict())
    assert restored == result.session
    next_event = orp.SlotUpdate("date", "2026-05-06")
    live = engine.step(result.session, next_event, now=700.0)
    after = engine.step(restored, next_event, now=700.0)
    assert after.session.to_dict() == live.session.to_dict()
    assert after.trace.to_dict() == live.trace.to_dict()


def test_same_events_same_trace(booking):
    def run():
        engine = make_engine(booking)
        result = start(engine)
        out = []
        for index, event in enumerate([orp.SlotUpdate("is_right_person", True),
                                       orp.SlotUpdate("party_size", 12)]):
            result = engine.step(result.session, event, now=10.0 + index)
            out.append(result.trace.to_dict())
        return out
    assert run() == run()


def test_trace_explains_the_decision(engine):
    result = walk(engine, start(engine), orp.SlotUpdate("is_right_person", True),
                  orp.SlotUpdate("party_size", 6))
    assert result.trace.why() == "edge party_size→pick_date: party_size(6) <= max_party(8)"
    assert result.trace.transitions == ["party_size→pick_date"]
    assert ("party_size", 6, "accepted", "model") in result.trace.slot_writes
    assert result.trace.status == "advanced" and result.trace.step_seq == 3


def test_engine_refuses_unresolved_placeholders(booking):
    with pytest.raises(orp.GraphValidationError, match="placeholder"):
        orp.Engine(booking, renderer=orp.renderers.XmlRenderer())


def test_engine_rejects_a_session_from_another_graph(engine, booking_builder):
    other = orp.GraphBuilder("other", version="9", entry="a")
    other.say("a", speech="x").go("z")
    other.terminal("z")
    foreign = orp.Engine(other.freeze(), renderer=orp.renderers.XmlRenderer()).start(
        "s", now=1.0).session
    with pytest.raises(orp.GraphMismatchError):
        engine.step(foreign, orp.UserTurn(), now=2.0)


def test_now_comes_from_the_clock_or_must_be_given(booking):
    ticking = make_engine(booking, clock=type("C", (), {"now": lambda self: 42.0})())
    assert ticking.start("s", context={"name": "A"}).session.runtime.started_at == 42.0
    with pytest.raises(orp.SessionError, match="now="):
        make_engine(booking).start("s", context={"name": "A"})


def test_initial_slots_and_defaults_at_start():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.str("channel", default="phone"), orp.Slot.int("n", min=1))
    builder.ask("ask", speech="How many?", slots=["n"]).go("end", when=S("n") >= 1)
    builder.terminal("end")
    engine = orp.Engine(builder.freeze(), renderer=orp.renderers.XmlRenderer())
    first = engine.start("s", slots={"n": 3}, now=1.0)
    assert first.status is orp.StepStatus.TERMINAL            # n was known, so it skipped
    assert first.session.slots == {"channel": "phone", "n": 3}
    with pytest.raises(orp.SessionError, match="initial value"):
        engine.start("s", slots={"n": 0}, now=1.0)


def test_unknown_event_type_is_an_error(engine):
    with pytest.raises(orp.SessionError):
        engine.step(start(engine).session, object(), now=1.0)  # type: ignore[arg-type]
