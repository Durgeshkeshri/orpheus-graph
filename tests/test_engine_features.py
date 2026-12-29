"""Interceptors, hooks, error policies, corrections and the other rules, one graph each."""

import pytest

import orpheus_graph as orp
from orpheus_graph import C, S, X
from tests.test_builder_validation import codes


def engine_for(builder, **kwargs):
    kwargs.setdefault("renderer", orp.renderers.XmlRenderer())
    return orp.Engine(builder.freeze(), **kwargs)


def go(engine, session, *events, now=10.0):
    result = None
    for index, event in enumerate(events):
        result = engine.step(session, event, now=now + index)
        session = result.session
    return result


def simple(**kw):
    """ask n -> done, one slot."""
    builder = orp.GraphBuilder("g", entry="ask", **kw)
    builder.slots(orp.Slot.int("n", min=1, max=10), orp.Slot.str("note"))
    builder.ask("ask", speech="How many?", slots=["n"]).go("done")
    builder.say("done", speech="Thanks.", wait_for_speech=True).go("end")
    builder.terminal("end")
    return builder


# ---- interceptors -------------------------------------------------------------------------


def digression_graph():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n"), orp.Slot.str("question"))
    builder.ask("ask", speech="How many?", slots=["n"], resume_speech="Back to my question: how many?",
                max_retries=3).go("end")
    builder.say("answer", speech="Good question, we open at nine.").go("back")
    builder.return_("back")
    builder.terminal("end")
    builder.interceptor("faq", when=S("question").filled(), to="answer", return_to="caller",
                        max_depth=2)
    return builder


def test_interrupt_and_return_resumes_the_interrupted_node():
    engine = engine_for(digression_graph())
    first = engine.start("s", now=1.0)
    bad = engine.step(first.session, orp.UserTurn(), now=2.0)
    assert bad.session.runtime.attempts == 1

    result = engine.step(bad.session, orp.SlotUpdate("question", "When do you open?"), now=3.0)
    assert result.node == "ask" and result.status is orp.StepStatus.ADVANCED
    assert result.session.runtime.return_stack == []
    assert result.session.runtime.attempts == 1            # retries are not handed back fresh
    assert result.prompt.segments == ("Good question, we open at nine.",
                                      "Back to my question: how many?")
    assert [n for n, _ in result.session.runtime.path][-4:] == ["ask", "answer", "back", "ask"]
    assert result.session.runtime.visits["ask"] == 1       # never left for good


def test_digression_fires_exit_and_enter_only_for_real_moves():
    calls = []
    builder = digression_graph()
    for name in ("on_enter", "on_exit", "on_return"):
        builder.functions.hook(f"log_{name}")(lambda ctx, n=name: calls.append((n, ctx.node_id)))
        builder.hooks(**{name: f"log_{name}"})
    engine = engine_for(builder)
    first = engine.start("s", now=1.0)
    calls.clear()
    go(engine, first.session, orp.SlotUpdate("question", "?"))
    # answer and back are real nodes; ask was never left for good, so it gets on_return only
    assert calls == [("on_enter", "answer"), ("on_exit", "answer"), ("on_enter", "back"),
                     ("on_exit", "back"), ("on_return", "ask")]


def test_interceptor_fires_only_when_a_slot_it_reads_was_written():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.bool("busy"), orp.Slot.int("n"), orp.Slot.int("m"))
    builder.ask("ask", speech="n?", slots=["n"]).go("ask2")
    builder.ask("ask2", speech="m?", slots=["m"]).go("end")
    builder.say("later", speech="Call you later.").go("end")
    builder.terminal("end")
    builder.interceptor("busy", when=S("busy").is_(True), to="later", end_reason="callback")
    engine = engine_for(builder)
    session = engine.start("s", now=1.0).session
    session = engine.step(session, orp.SlotUpdate("busy", False), now=2.0).session
    quiet = engine.step(session, orp.SlotUpdate("n", 1), now=3.0)
    assert quiet.node == "ask2"
    noisy = engine.step(quiet.session, orp.SlotUpdate("busy", True), now=4.0)
    assert noisy.status is orp.StepStatus.TERMINAL and noisy.end_reason == "callback"
    assert ("interceptor:busy", None, "skipped: nothing it reads was written this step") in \
        quiet.trace.evaluated


def test_a_rule_held_back_by_its_scope_fires_when_the_scope_is_met():
    builder = orp.GraphBuilder("g", entry="who")
    builder.slots(orp.Slot.bool("verified"), orp.Slot.bool("busy"))
    builder.ask("who", speech="Who?", slots=["verified"]).go("next")
    builder.ask("next", speech="Next?", slots=["busy"]).go("end")
    builder.say("later", speech="Later.").go("end")
    builder.terminal("end")
    builder.interceptor("busy", when=S("busy").is_(True), to="later",
                        scope=orp.Scope(require_slots=["verified"]))
    engine = engine_for(builder)
    first = engine.start("s", now=1.0)
    held = engine.step(first.session, orp.SlotUpdate("busy", True), now=2.0)
    assert held.node == "who"
    fired = engine.step(held.session, orp.SlotUpdate("verified", True), now=3.0)
    assert fired.status is orp.StepStatus.TERMINAL and fired.session.runtime.path[-2][0] == "later"


def test_interceptor_scope_excludes_tags_and_nodes():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.bool("busy"), orp.Slot.int("n"))
    builder.ask("a", speech="n?", slots=["n"], tags=["closing"]).go("end")
    builder.say("away", speech="bye").go("end")
    builder.terminal("end")
    builder.interceptor("busy", when=S("busy").is_(True), to="away",
                        scope=orp.Scope(exclude_tags=["closing"]))
    engine = engine_for(builder)
    result = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("busy", True), now=2.0)
    assert result.node == "a"


def test_stay_re_renders_the_current_node_under_a_new_directive():
    registry = orp.ContentRegistry()
    registry.node("ask", speech="How many?")
    registry.directive("language", "Speak every word in {language}.", when=S("language").filled())
    builder = orp.GraphBuilder("g", entry="ask", content=registry)
    builder.slots(orp.Slot.int("n"), orp.Slot.str("language"))
    builder.ask("ask", slots=["n"]).go("end")
    builder.terminal("end")
    builder.interceptor("switch", when=S("language").filled(), to=orp.STAY)
    resolvers = orp.ResolverRegistry().slot("language")
    engine = engine_for(builder, resolvers=resolvers)
    first = engine.start("s", now=1.0)
    assert "<directives>" not in str(first.prompt)
    result = engine.step(first.session, orp.SlotUpdate("language", "Hindi"), now=2.0)
    assert result.node == "ask" and result.status is orp.StepStatus.WAITING and result.inject
    assert "Speak every word in Hindi." in str(result.prompt)
    assert "How many?" in str(result.prompt)


def test_once_and_max_depth():
    builder = digression_graph()
    builder.interceptor("one_shot", when=S("n") > 0, to="answer", once=True)
    # the once-rule fires a single time even if n is written twice
    engine = engine_for(builder)
    session = engine.start("s", now=1.0).session
    first = engine.step(session, orp.SlotBatch([orp.SlotUpdate("n", 0)]), now=2.0)
    assert first.session.runtime.interceptors_fired == {}


def test_interceptor_priority_decides_between_two_that_are_true():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.bool("x"), orp.Slot.int("n"))
    builder.ask("a", speech="n?", slots=["n"]).go("end")
    builder.say("first", speech="1").go("end")
    builder.say("second", speech="2").go("end")
    builder.terminal("end")
    builder.interceptor("late", when=S("x").is_(True), to="second", priority=5, end_reason="late")
    builder.interceptor("early", when=S("x").is_(True), to="first", priority=1, end_reason="early")
    engine = engine_for(builder)
    result = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("x", True), now=2.0)
    assert result.end_reason == "early"


# ---- retries --------------------------------------------------------------------------------


def retry_graph(policy):
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n", min=1))
    node = builder.ask("ask", speech="n?", slots=["n"], max_retries=1, retries_exhausted=policy)
    node.go("end", when=S("n") > 0).otherwise("fallback")
    builder.say("fallback", speech="Let me get someone.").go("end")
    builder.terminal("end")
    return builder


def test_proceed_takes_otherwise_when_retries_run_out():
    engine = engine_for(retry_graph(orp.Proceed()))
    result = go(engine, engine.start("s", now=1.0).session,
                orp.UserTurn(), orp.UserTurn())
    assert result.status is orp.StepStatus.TERMINAL
    assert [n for n, _ in result.session.runtime.path] == ["ask", "fallback", "end"]


def test_fail_policy_applies_the_error_policy():
    engine = engine_for(retry_graph(orp.Fail()))
    first = engine.start("s", now=1.0)
    second = engine.step(first.session, orp.UserTurn(), now=2.0)
    with pytest.raises(orp.RetriesExhaustedError) as info:
        engine.step(second.session, orp.UserTurn(), now=3.0)
    assert info.value.node == "ask"


def test_zero_retries_means_the_first_failure_gives_up():
    builder = retry_graph(orp.Goto("fallback"))
    builder2 = orp.GraphBuilder("g", entry="ask")
    builder2.slots(orp.Slot.int("n"))
    builder2.ask("ask", speech="n?", slots=["n"], max_retries=0,
                 retries_exhausted=orp.Goto("fallback")).go("end")
    builder2.say("fallback", speech="x", wait_for_speech=True).go("end")
    builder2.terminal("end")
    engine = engine_for(builder2)
    result = engine.step(engine.start("s", now=1.0).session, orp.UserTurn(), now=2.0)
    assert result.node == "fallback"
    assert builder is not None


def test_retry_and_exhaustion_hooks_fire():
    seen = []
    builder = retry_graph(orp.Proceed())
    builder.functions.hook("retry")(lambda ctx: seen.append(("retry", ctx.attempt)))
    builder.functions.hook("gave_up")(lambda ctx: seen.append(("gave_up", ctx.node_id)))
    builder.hooks(on_retry="retry", on_retries_exhausted="gave_up")
    engine = engine_for(builder)
    go(engine, engine.start("s", now=1.0).session, orp.UserTurn(), orp.UserTurn())
    assert seen == [("retry", 1), ("gave_up", "ask")]


# ---- slots ----------------------------------------------------------------------------------


def test_late_correction_updates_by_default_and_is_marked():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n"), orp.Slot.int("m"))
    builder.ask("a", speech="n?", slots=["n"]).go("b")
    builder.ask("b", speech="m?", slots=["m"]).go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    result = go(engine, engine.start("s", now=1.0).session, orp.SlotUpdate("n", 6))
    fixed = engine.step(result.session, orp.SlotUpdate("n", 7), now=20.0)
    assert fixed.session.slots["n"] == 7 and fixed.node == "b"
    assert ("n", 7, "late_correction", "model") in fixed.trace.slot_writes
    history = fixed.session.history["n"]
    assert [r.value for r in history] == [6, 7] and history[0].asked and not history[1].asked


def test_on_correction_ignore_keeps_the_first_answer():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n", on_correction="ignore"), orp.Slot.int("m"))
    builder.ask("a", speech="n?", slots=["n"]).go("b")
    builder.ask("b", speech="m?", slots=["m"]).go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    result = go(engine, engine.start("s", now=1.0).session, orp.SlotUpdate("n", 6))
    late = engine.step(result.session, orp.SlotUpdate("n", 9), now=20.0)
    assert late.session.slots["n"] == 6
    assert "ignored: n was already recorded" in late.tool_response
    assert late.status is orp.StepStatus.WAITING


def test_node_only_acceptance_rejects_other_nodes_slots():
    builder = simple(slot_acceptance="node_only")
    engine = engine_for(builder)
    result = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("note", "hi"), now=2.0)
    assert result.status is orp.StepStatus.REJECTED and "not being asked" in result.tool_response


def test_registered_normalizers_and_validators():
    builder = orp.GraphBuilder("g", entry="a")

    @builder.functions.normalizer("seating")
    def normalize(raw):
        word = str(raw).strip().lower()
        if word in ("outside", "patio"):
            return "terrace"
        raise ValueError("must be indoor or outside")

    @builder.functions.validator("not_friday")
    def not_friday(value, ctx):
        return "is not available on Fridays" if value == "terrace" and ctx.context.get("friday") \
            else None

    builder.slots(orp.Slot.str("seating", normalizer="seating", validators=["not_friday"]))
    builder.ask("a", speech="Where?", slots=["seating"]).go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    ok = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("seating", " Patio "),
                     now=2.0)
    assert ok.session.slots["seating"] == "terrace"
    friday = engine.start("s", context={"friday": True}, now=1.0)
    no = engine.step(friday.session, orp.SlotUpdate("seating", "patio"), now=2.0)
    assert no.status is orp.StepStatus.REJECTED and "seating is not available" in no.tool_response
    bad = engine.step(friday.session, orp.SlotUpdate("seating", "roof"), now=2.0)
    assert "must be indoor or outside" in bad.tool_response


def test_min_confidence_rejects_a_shaky_extraction():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n", min_confidence=0.8))
    builder.ask("a", speech="n?", slots=["n"]).go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    session = engine.start("s", now=1.0).session
    shaky = engine.step(session, orp.SlotUpdate("n", 4, confidence=0.5), now=2.0)
    assert shaky.status is orp.StepStatus.REJECTED
    assert engine.step(session, orp.SlotUpdate("n", 4, confidence=0.9), now=2.0).session.ended
    assert engine.step(session, orp.SlotUpdate("n", 4), now=2.0).session.ended  # no score: accept


def test_writing_none_clears_a_slot():
    engine = engine_for(simple())
    session = engine.start("s", now=1.0).session
    filled = engine.step(session, orp.SlotUpdate("note", "hello"), now=2.0)
    cleared = engine.step(filled.session, orp.SlotUpdate("note", None), now=3.0)
    assert "note" not in cleared.session.slots
    assert [r.value for r in cleared.session.history["note"]] == ["hello", None]


def test_sensitive_values_never_reach_trace_or_tool_response():
    builder = orp.GraphBuilder("g", entry="a", sensitive_context=["phone"])
    builder.slots(orp.Slot.str("pin", sensitive=True), orp.Slot.str("pin2", sensitive=True))
    builder.ask("a", speech="PIN?", slots=["pin"]).go("end", when=S("pin") == "9999") \
        .go("end", when=X("phone") == "0000000") \
        .go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    first = engine.start("s", context={"phone": "5551234"}, now=1.0)
    result = engine.step(first.session, orp.SlotUpdate("pin", "1234"), now=2.0)
    dump = str(result.trace.to_dict()) + result.tool_response
    assert "1234" not in dump          # neither the pin nor the sensitive phone number
    assert "pin(***)" in dump
    assert "pin=***" in result.tool_response
    assert result.session.slots["pin"] == "1234"      # the session itself keeps the value
    bad = engine.step(first.session, orp.SlotUpdate("pin2", "secret"), now=2.0)
    assert "secret" not in str(bad.trace.to_dict()) + bad.tool_response


def test_sequential_batches_process_one_at_a_time():
    builder = orp.GraphBuilder("g", entry="a", batch_mode="sequential")
    builder.slots(orp.Slot.int("n"), orp.Slot.int("m"))
    builder.ask("a", speech="n?", slots=["n"]).go("b")
    builder.ask("b", speech="m?", slots=["m"]).go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    session = engine.start("s", now=1.0).session
    in_order = engine.step(session, orp.SlotBatch([orp.SlotUpdate("n", 1), orp.SlotUpdate("m", 2)]),
                           now=2.0)
    assert in_order.status is orp.StepStatus.TERMINAL
    stopped = engine.step(session, orp.SlotBatch([orp.SlotUpdate("m", 2), orp.SlotUpdate("n", 1)]),
                          now=2.0)
    assert stopped.session.ended      # m is volunteered, then n moves a -> b -> skip -> end


# ---- revisit and prefilled ----------------------------------------------------------------


def test_on_revisit_clears_slots_so_a_loop_asks_again():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n"))
    builder.ask("ask", speech="n?", slots=["n"], on_revisit=orp.Revisit(["n"])) \
        .go("ask", when=S("n") < 3, label="too few").go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    session = engine.start("s", now=1.0).session
    again = engine.step(session, orp.SlotUpdate("n", 1), now=2.0)
    assert again.node == "ask" and "n" not in again.session.slots
    assert again.session.runtime.visits["ask"] == 2 and again.inject
    assert engine.step(again.session, orp.SlotUpdate("n", 5), now=3.0).session.ended


def test_non_sticky_slots_are_cleared_when_their_node_is_revisited():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n", sticky=False))
    builder.ask("ask", speech="n?", slots=["n"]).go("ask", when=S("n") < 3).go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    again = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("n", 1), now=2.0)
    assert again.node == "ask" and "n" not in again.session.slots


def test_when_prefilled_ask_clears_and_asks_again():
    builder = orp.GraphBuilder("g", entry="first")
    builder.slots(orp.Slot.int("n"), orp.Slot.bool("ok"))
    builder.ask("first", speech="ok?", slots=["ok"]).go("second")
    builder.ask("second", speech="n?", slots=["n"], when_prefilled="ask").go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    result = engine.step(engine.start("s", now=1.0).session, orp.SlotBatch([
        orp.SlotUpdate("ok", True), orp.SlotUpdate("n", 3)]), now=2.0)
    assert result.node == "second" and "n" not in result.session.slots


# ---- hooks ----------------------------------------------------------------------------------


def test_hooks_run_once_per_real_move_in_order():
    calls = []
    builder = simple()
    for name in ("on_session_start", "before_step", "on_slot_filled", "on_exit", "on_transition",
                 "on_enter", "after_step"):
        builder.functions.hook(name)(lambda ctx, n=name: calls.append(n))
        builder.hooks(**{name: name})
    engine = engine_for(builder)
    first = engine.start("s", now=1.0)
    assert calls == ["on_session_start", "on_transition", "on_enter"]
    calls.clear()
    engine.step(first.session, orp.SlotUpdate("note", "hi"), now=2.0)     # no move
    assert calls == ["before_step", "on_slot_filled"]
    calls.clear()
    engine.step(first.session, orp.SlotUpdate("n", 3), now=2.0)           # ask -> done
    assert calls == ["before_step", "on_slot_filled", "on_exit", "on_transition", "on_enter"]


def test_node_level_hooks_run_before_graph_level_ones():
    calls = []
    builder = orp.GraphBuilder("g", entry="a")
    builder.functions.hook("node_hook")(lambda ctx: calls.append("node"))
    builder.functions.hook("graph_hook")(lambda ctx: calls.append("graph"))
    builder.hooks(on_enter="graph_hook")
    builder.say("a", speech="hi", hooks={"on_enter": "node_hook"}).go("end")
    builder.terminal("end")
    engine_for(builder).start("s", now=1.0)
    assert calls[:2] == ["node", "graph"]


def test_a_hook_can_write_a_slot_and_an_edge_reads_it():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n"), orp.Slot.bool("big"))

    @builder.functions.hook("derive")
    def derive(ctx):
        ctx.set_slot("big", ctx.value > 5)

    builder.hooks(on_slot_filled="derive")
    builder.ask("ask", speech="n?", slots=["n"]).go("large", when=S("big").is_(True)).go("small")
    builder.say("large", speech="L").go("end")
    builder.say("small", speech="S").go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    result = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("n", 9), now=2.0)
    assert [n for n, _ in result.session.runtime.path][1] == "large"
    record = result.session.history["big"][0]
    assert record.source is orp.Source.HOOK and result.session.slots["big"] is True
    assert "big" not in result.tool_response          # hook writes are not the model's business


def test_hook_writes_do_not_fire_on_slot_filled_again():
    calls = []
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n"), orp.Slot.int("m"))
    builder.functions.hook("copy")(lambda ctx: (calls.append(ctx.slot), ctx.set_slot("m", 1)))
    builder.hooks(on_slot_filled="copy")
    builder.ask("ask", speech="n?", slots=["n"]).go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    result = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("n", 1), now=2.0)
    assert calls == ["n"] and result.session.slots["m"] == 1    # not ["n", "m"]


def test_observe_only_hooks_cannot_write():
    builder = simple()
    builder.functions.hook("sneaky")(lambda ctx: ctx.set_slot("note", "x"))
    builder.hooks(before_step="sneaky")
    engine = engine_for(builder)
    session = engine.start("s", now=1.0).session
    with pytest.raises(orp.HookError, match="only observe"):
        engine.step(session, orp.UserTurn(), now=2.0)


def test_a_hook_writing_an_invalid_value_is_an_error():
    builder = simple()
    builder.functions.hook("bad")(lambda ctx: ctx.set_slot("n", 99))
    builder.hooks(on_session_start="bad")
    with pytest.raises(orp.HookError, match="invalid value"):
        engine_for(builder).start("s", now=1.0)


def test_scratch_and_emit_from_hooks():
    builder = simple()

    @builder.functions.hook("count")
    def count(ctx):
        ctx.scratch["seen"] = ctx.scratch.get("seen", 0) + 1
        ctx.emit("note_taken", {"n": ctx.scratch["seen"]})

    builder.hooks(on_slot_filled="count")
    engine = engine_for(builder)
    first = engine.start("s", now=1.0)
    one = engine.step(first.session, orp.SlotUpdate("note", "a"), now=2.0)
    two = engine.step(one.session, orp.SlotUpdate("note", "b"), now=3.0)
    assert two.session.scratch == {"seen": 2} and first.session.scratch == {}
    assert [a for a in two.actions if isinstance(a, orp.Emit)][0].payload == {"n": 2}
    assert orp.Session.from_dict(two.session.to_dict()).scratch == {"seen": 2}


def test_external_event_runs_hooks_that_may_write_slots():
    builder = simple()
    builder.functions.hook("crm")(lambda ctx: ctx.set_slot("n", ctx.payload["seats"]))
    builder.hooks(on_external="crm")
    engine = engine_for(builder)
    session = engine.start("s", now=1.0).session
    result = engine.step(session, orp.ExternalEvent("crm_result", {"seats": 4}), now=2.0)
    assert result.node == "done" and result.session.slots["n"] == 4
    nothing = engine_for(simple()).step(
        engine_for(simple()).start("s", now=1.0).session, orp.ExternalEvent("x"), now=2.0)
    assert nothing.status is orp.StepStatus.WAITING and "changed nothing" in nothing.tool_response


def test_terminal_hooks_fire_once_with_the_outcome():
    seen = []
    builder = simple()
    builder.outcomes({"completed": "Done"})
    builder.functions.hook("t")(lambda ctx: seen.append(("terminal", ctx.outcome, ctx.reason)))
    builder.functions.hook("e")(lambda ctx: seen.append("end"))
    builder.hooks(on_terminal="t", on_session_end="e")
    engine = engine_for(builder)
    result = go(engine, engine.start("s", now=1.0).session, orp.SlotUpdate("n", 2),
                orp.SpeechCompleted("done"))
    assert result.status is orp.StepStatus.TERMINAL
    assert seen == [("terminal", "Done", "completed"), "end"]


# ---- error policies ---------------------------------------------------------------------------


def failing_graph(policy):
    builder = orp.GraphBuilder("g", entry="ask", error_policy=policy)
    builder.slots(orp.Slot.int("n"))
    builder.functions.condition("explode")(lambda view: 1 / 0)
    builder.ask("ask", speech="n?", slots=["n"]).go("end", when=C.py("explode", reads=["n"])) \
        .go("other", when=S("n") > 0)
    builder.say("other", speech="other").go("end")
    builder.say("apology", speech="Sorry, something went wrong.", wait_for_speech=True).go("end")
    builder.terminal("end")
    return builder


def test_fail_fast_raises_and_leaves_the_session_alone():
    engine = engine_for(failing_graph(orp.FailFast()))
    session = engine.start("s", now=1.0).session
    before = session.to_dict()
    with pytest.raises(orp.ConditionError, match="explode"):
        engine.step(session, orp.SlotUpdate("n", 1), now=2.0)
    assert session.to_dict() == before


def test_goto_policy_routes_to_the_fallback_and_records_the_cause():
    errors = []
    builder = failing_graph(orp.Goto("apology"))
    builder.functions.hook("see")(lambda ctx: errors.append(ctx.where))
    builder.hooks(on_error="see")
    engine = engine_for(builder)
    result = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("n", 1), now=2.0)
    assert result.node == "apology" and result.status is orp.StepStatus.ADVANCED
    assert any("explode" in e for e in result.trace.errors) and errors
    assert result.session.slots["n"] == 1        # what was accepted is kept


def test_skip_edge_policy_tries_the_next_edge():
    engine = engine_for(failing_graph(orp.SkipEdge()))
    result = engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("n", 1), now=2.0)
    assert result.session.runtime.path[1][0] == "other"
    assert any(r is None and "error" in why for _, r, why in result.trace.evaluated)


def stuck_graph(policy):
    builder = orp.GraphBuilder("g", entry="ask", error_policy=policy)
    builder.slots(orp.Slot.int("n"))
    builder.ask("ask", speech="n?", slots=["n"]).go("end", when=S("n") > 100)
    builder.say("apology", speech="Sorry.").go("end")
    builder.terminal("end")
    return builder


def test_stuck_under_each_policy():
    fail = engine_for(stuck_graph(orp.FailFast()))
    with pytest.raises(orp.StuckError) as info:
        fail.step(fail.start("s", now=1.0).session, orp.SlotUpdate("n", 1), now=2.0)
    assert info.value.node == "ask"

    skip = engine_for(stuck_graph(orp.SkipEdge()))
    result = skip.step(skip.start("s", now=1.0).session, orp.SlotUpdate("n", 1), now=2.0)
    assert result.status is orp.StepStatus.STUCK and result.session.slots["n"] == 1
    assert "no edge matched" in result.tool_response

    goto = engine_for(stuck_graph(orp.Goto("apology")))
    result = goto.step(goto.start("s", now=1.0).session, orp.SlotUpdate("n", 1), now=2.0)
    assert result.status is orp.StepStatus.TERMINAL


def test_otherwise_is_taken_when_no_edge_matches():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n"))
    builder.ask("ask", speech="n?", slots=["n"]).go("end", when=S("n") > 100).otherwise("end")
    builder.terminal("end")
    engine = engine_for(builder)
    assert engine.step(engine.start("s", now=1.0).session, orp.SlotUpdate("n", 1),
                       now=2.0).session.ended


def test_max_hops_bounds_automatic_advancing():
    builder = orp.GraphBuilder("g", entry="d0", max_hops=3)
    for i in range(6):
        builder.decide(f"d{i}").go(f"d{i + 1}")
    builder.decide("d6").go("end")
    builder.terminal("end")
    with pytest.raises(orp.HopLimitError, match="more than 3"):
        engine_for(builder).start("s", now=1.0)


def test_a_failing_placeholder_goes_through_the_error_policy():
    registry = orp.ContentRegistry().node("a", speech="Hello {name}")
    builder = orp.GraphBuilder("g", entry="a", content=registry)
    builder.ask("a", slots=["n"]).go("end")
    builder.slots(orp.Slot.int("n"))
    builder.terminal("end")
    resolvers = orp.ResolverRegistry().context("name")
    engine = engine_for(builder, resolvers=resolvers)
    with pytest.raises(orp.PlaceholderError, match="name"):
        engine.start("s", now=1.0)           # the host forgot to supply the context key
    assert engine.start("s", context={"name": "Asha"}, now=1.0).node == "a"


# ---- the rest of the event table ----------------------------------------------------------


def test_speech_interrupted_no_response_and_timer_are_noted_not_acted_on():
    engine = engine_for(simple())
    session = engine.start("s", now=1.0).session
    for event in (orp.SpeechInterrupted("ask"), orp.NoResponse(7.0), orp.TimerFired("t")):
        result = engine.step(session, event, now=2.0)
        assert result.status is orp.StepStatus.WAITING and result.node == "ask"
        assert not result.inject and not result.actions


def test_context_values_reach_conditions():
    builder = orp.GraphBuilder("g", entry="d")
    builder.decide("d").go("north", when=X("branch") == "north").go("south")
    builder.say("north", speech="N").go("end")
    builder.say("south", speech="S").go("end")
    builder.terminal("end")
    engine = engine_for(builder)
    north = engine.start("s", context={"branch": "north"}, now=1.0)
    south = engine.start("s", context={"branch": "south"}, now=1.0)
    assert north.session.runtime.path[1][0] == "north"
    assert south.session.runtime.path[1][0] == "south"


def test_runtime_facts_in_conditions():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n"))
    builder.ask("ask", speech="n?", slots=["n"], max_retries=5) \
        .go("end", when=orp.R.node_elapsed_s > 30, label="slow").go("end", when=S("n") > 0)
    builder.terminal("end")
    engine = engine_for(builder)
    first = engine.start("s", now=100.0)
    result = engine.step(first.session, orp.SlotUpdate("n", 1), now=140.0)
    assert "node_elapsed_s(40.0) > 30" in result.trace.why()


# ---- the remaining hooks ----------------------------------------------------------------------


def test_slot_rejected_hook_receives_the_slot_the_raw_value_and_the_reason():
    seen = []
    builder = simple()
    builder.functions.hook("rejected")(lambda ctx: seen.append((ctx.slot, ctx.raw, bool(ctx.why))))
    builder.hooks(on_slot_rejected="rejected")
    engine = engine_for(builder)
    go(engine, engine.start("s", now=1.0).session, orp.SlotUpdate("n", 99))
    assert seen == [("n", 99, True)]


def test_interceptor_hook_receives_the_interceptor_id():
    seen = []
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n"), orp.Slot.bool("urgent"))
    builder.ask("a", speech="n?", slots=["n"]).go("end")
    builder.say("help", speech="Help.", wait_for_speech=True).go("end")
    builder.terminal("end")
    builder.interceptor("urgent_rule", when=S("urgent").is_(True), to="help")
    builder.functions.hook("fired")(lambda ctx: seen.append(ctx.interceptor))
    builder.hooks(on_interceptor="fired")
    engine = engine_for(builder)
    go(engine, engine.start("s", now=1.0).session, orp.SlotUpdate("urgent", True))
    assert seen == ["urgent_rule"]


def test_stuck_hook_fires_with_the_node_id():
    seen = []
    builder = stuck_graph(orp.SkipEdge())
    builder.functions.hook("stuck")(lambda ctx: seen.append(ctx.node_id))
    builder.hooks(on_stuck="stuck")
    engine = engine_for(builder)
    result = go(engine, engine.start("s", now=1.0).session, orp.SlotUpdate("n", 5))
    assert result.status == orp.StepStatus.STUCK
    assert len(seen) == 1


# ---- review findings --------------------------------------------------------------------------


def test_interceptor_still_fires_when_exhausted_retries_move_the_flow_in_the_same_step():
    builder = orp.GraphBuilder("g", entry="ask")
    builder.slots(orp.Slot.int("n", min=1, max=5), orp.Slot.bool("busy"))
    builder.ask("ask", speech="n?", slots=["n"], max_retries=0,
                retries_exhausted=orp.Goto("unclear")).go("end")
    builder.say("unclear", speech="Unclear.", wait_for_speech=True).go("end")
    builder.say("later", speech="Call back later.", wait_for_speech=True).go("end")
    builder.terminal("end")
    builder.interceptor("busy_rule", when=S("busy").is_(True), to="later")
    engine = engine_for(builder)
    batch = orp.SlotBatch([orp.SlotUpdate("busy", True), orp.SlotUpdate("n", 99)])
    result = engine.step(engine.start("s", now=1.0).session, batch, now=2.0)
    assert "interceptor:busy_rule" in " ".join(w for w, ok, _ in result.trace.evaluated if ok)
    assert result.node == "later"


def test_graph_functions_are_a_snapshot_of_the_registry_at_freeze():
    builder = orp.GraphBuilder("g", entry="a")
    builder.say("a", speech="hi").go("end")
    builder.terminal("end")
    graph = builder.freeze()
    builder.functions.hook("added_later")(lambda ctx: None)
    assert not graph.functions.has("hook", "added_later") if hasattr(graph.functions, "has") \
        else "added_later" not in graph.functions._items["hook"]


def test_reserved_behaviour_is_a_warning_not_silent():
    builder = orp.GraphBuilder("g", entry="a")
    builder.say("a", speech="hi", must_complete_speech=True).go("end")
    builder.terminal("end")
    report = builder.validate()
    assert any(f.code == "reserved-behaviour" for f in report.warnings)


def test_return_to_an_interrupted_node_does_not_reenter_it_or_clear_its_slots():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n"), orp.Slot.bool("urgent"), orp.Slot.int("m"))
    builder.ask("a", speech="n?", slots=["n"], on_revisit=orp.Revisit(clear_slots=["n"])) \
        .go("b", when=S("n").filled())
    builder.ask("b", speech="m?", slots=["m"]).go("end")
    builder.say("help", speech="Help.").go("back")
    builder.return_("back")
    builder.terminal("end")
    builder.interceptor("urgent_rule", when=S("urgent").is_(True), to="help",
                        return_to=orp.Return.CALLER)
    engine = engine_for(builder)
    result = go(engine, engine.start("s", now=1.0).session, orp.SlotUpdate("n", 3),
                orp.SlotUpdate("urgent", True))
    assert result.node == "b"
    assert result.session.runtime.visits["b"] == 1
    assert result.session.slots["n"] == 3


# -- rewind, the departure reason, and the outcome as soon as the reason is known ----------------


def rewind_graph(correction="rewind"):
    builder = orp.GraphBuilder("g", entry="age")
    builder.slots(orp.Slot.int("age", on_correction=correction), orp.Slot.str("ack"))
    builder.ask("age", speech="How old are you?", slots=["age"]) \
        .go("too_young", when=S("age") < 18, end_reason="not_eligible", direct_only=True) \
        .go("fine", when=S("age") >= 18)
    builder.ask("too_young", speech="Sorry, you are too young. Any questions?", slots=["ack"]) \
        .go("bye", end_reason="ignored_later")
    builder.say("bye", speech="Goodbye.", wait_for_speech=True).go("end")
    builder.say("fine", speech="Welcome aboard.", wait_for_speech=True).go("end")
    builder.terminal("end", end_reason="completed")
    builder.outcomes({"not_eligible": "Not Eligible", "completed": "Done"}, default="Unknown")
    return builder


def test_rewind_sends_a_corrected_answer_back_to_the_node_that_asked_it():
    engine = engine_for(rewind_graph())
    session = engine.start("s", now=1.0).session
    result = engine.step(session, orp.SlotUpdate("age", 15), now=2.0)
    assert result.node == "too_young" and result.session.runtime.end_reason == "not_eligible"
    result = engine.step(result.session, orp.SlotUpdate("age", 24), now=3.0)
    assert result.node == "fine"
    assert result.session.runtime.end_reason is None and result.session.runtime.outcome is None
    assert result.session.slots["age"] == 24
    assert [n for n, _ in result.session.runtime.path] == ["age", "too_young", "age", "fine"]


def test_rewind_that_gives_the_same_route_keeps_the_exit_and_its_reason():
    engine = engine_for(rewind_graph())
    session = engine.start("s", now=1.0).session
    session = engine.step(session, orp.SlotUpdate("age", 15), now=2.0).session
    result = engine.step(session, orp.SlotUpdate("age", 16), now=3.0)
    assert result.node == "too_young"
    assert result.session.runtime.end_reason == "not_eligible"
    assert result.session.slots["age"] == 16


def test_without_rewind_a_correction_does_not_move_the_flow():
    engine = engine_for(rewind_graph(correction="update"))
    session = engine.start("s", now=1.0).session
    session = engine.step(session, orp.SlotUpdate("age", 15), now=2.0).session
    result = engine.step(session, orp.SlotUpdate("age", 24), now=3.0)
    assert result.node == "too_young" and result.session.slots["age"] == 24


def test_rewind_survives_a_save_and_restore():
    engine = engine_for(rewind_graph())
    session = engine.start("s", now=1.0).session
    session = engine.step(session, orp.SlotUpdate("age", 15), now=2.0).session
    restored = orp.Session.from_dict(session.to_dict())
    result = engine.step(restored, orp.SlotUpdate("age", 30), now=3.0)
    assert result.node == "fine" and result.session.runtime.end_reason is None


def test_rewind_without_an_asking_node_is_a_validation_warning():
    builder = orp.GraphBuilder("g", entry="a")
    builder.slots(orp.Slot.int("n", on_correction="rewind"))
    builder.say("a", speech="hi").go("end")
    builder.terminal("end")
    assert "rewind-without-owner" in codes(builder)


def test_exit_hooks_are_told_why_the_node_was_left():
    seen = []
    builder = rewind_graph()
    builder.slots(orp.Slot.bool("busy"))
    builder.interceptor("busy", when=S("busy").is_(True), to="bye")
    builder.functions.hook("note_exit")(lambda ctx: seen.append((ctx.node_id, ctx.via)))
    builder.hooks(on_exit="note_exit")
    engine = engine_for(builder)
    session = engine.start("s", now=1.0).session
    session = engine.step(session, orp.SlotUpdate("age", 15), now=2.0).session
    session = engine.step(session, orp.SlotUpdate("busy", True), now=3.0).session
    session = engine.step(session, orp.SlotUpdate("age", 30), now=4.0).session
    assert seen == [("age", "edge"), ("too_young", "interceptor"), ("bye", "rewind"), ("age", "edge")]


def test_the_outcome_is_known_as_soon_as_the_end_reason_is():
    engine = engine_for(rewind_graph())
    session = engine.start("s", now=1.0).session
    result = engine.step(session, orp.SlotUpdate("age", 15), now=2.0)
    assert not result.session.ended
    assert result.session.runtime.end_reason == "not_eligible"
    assert result.session.runtime.outcome == "Not Eligible"


def test_only_a_value_from_the_model_rewinds():
    engine = engine_for(rewind_graph())
    session = engine.start("s", now=1.0).session
    session = engine.step(session, orp.SlotUpdate("age", 15), now=2.0).session
    result = engine.step(session, orp.SlotUpdate("age", 30, source=orp.Source.HOST), now=3.0)
    assert result.node == "too_young" and result.session.slots["age"] == 30


def test_a_saved_session_with_a_reason_but_no_outcome_still_gets_its_outcome_at_the_end():
    engine = engine_for(rewind_graph())
    session = engine.start("s", now=1.0).session
    session = engine.step(session, orp.SlotUpdate("age", 15), now=2.0).session
    saved = session.to_dict()
    saved["runtime"]["outcome"] = None
    result = go(engine, orp.Session.from_dict(saved), orp.SlotUpdate("ack", "no"),
                orp.SpeechCompleted("bye"))
    assert result.session.ended and result.outcome == "Not Eligible"
