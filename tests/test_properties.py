"""Property tests: purity, determinism and robustness of the engine on random event streams."""

from __future__ import annotations

import contextlib
import copy
import time

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import orpheus_graph as orp
from orpheus_graph import OrpheusError
from tests.conftest import make_booking_builder, make_engine

GRAPH = make_booking_builder().freeze()
SLOTS = ["is_right_person", "can_talk", "party_size", "date", "callback_time", "unknown_slot"]
VALUES = st.one_of(st.none(), st.booleans(), st.integers(-5, 50), st.text(max_size=8),
                   st.floats(allow_nan=False, allow_infinity=False))
NODES = list(GRAPH.nodes) + ["missing"]

EVENTS = st.one_of(
    st.builds(orp.SlotUpdate, st.sampled_from(SLOTS), VALUES),
    st.builds(lambda xs: orp.SlotBatch(xs),
              st.lists(st.builds(orp.SlotUpdate, st.sampled_from(SLOTS), VALUES), max_size=3)),
    st.builds(orp.UserTurn, st.text(max_size=10)),
    st.builds(orp.SpeechCompleted, st.sampled_from(NODES)),
    st.builds(orp.SpeechInterrupted, st.sampled_from(NODES)),
    st.builds(orp.NoResponse, st.floats(0, 100)),
    st.builds(orp.TimerFired, st.text(max_size=4)),
    st.builds(orp.ExternalEvent, st.text(max_size=4)),
    st.builds(orp.Resumed),
    st.builds(orp.Aborted),
)
FAST = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])


def _run(events: list[orp.Event]) -> tuple[orp.Session, list[str]]:
    engine = make_engine(GRAPH)
    result = engine.start("s", context={"name": "Sam"}, now=1000.0)
    session, statuses = result.session, [result.status.value]
    for i, event in enumerate(events):
        try:
            result = engine.step(session, event, now=1001.0 + i)
        except OrpheusError:
            statuses.append("error")
            continue
        session = result.session
        statuses.append(result.status.value)
    return session, statuses


def _traces(events: list[orp.Event]) -> list[object]:
    engine = make_engine(GRAPH)
    result = engine.start("s", context={"name": "Sam"}, now=1000.0)
    out: list[object] = [result.trace.to_dict()]
    session = result.session
    for i, event in enumerate(events):
        try:
            result = engine.step(session, event, now=1001.0 + i)
        except OrpheusError:
            out.append("error")
            continue
        session = result.session
        out.append(result.trace.to_dict())
    return out


@FAST
@given(st.lists(EVENTS, max_size=12))
def test_random_events_never_raise_anything_but_orpheus_errors(events: list[orp.Event]) -> None:
    _run(events)


@FAST
@given(st.lists(EVENTS, max_size=12))
def test_same_events_give_the_same_session(events: list[orp.Event]) -> None:
    first, statuses_a = _run(events)
    second, statuses_b = _run(events)
    assert first.to_dict() == second.to_dict()
    assert statuses_a == statuses_b
    assert _traces(events) == _traces(events)


@FAST
@given(st.lists(EVENTS, max_size=10), EVENTS)
def test_step_never_modifies_its_input_and_session_round_trips(
    events: list[orp.Event], last: orp.Event
) -> None:
    session, _ = _run(events)
    before = copy.deepcopy(session.to_dict())
    with contextlib.suppress(OrpheusError):
        make_engine(GRAPH).step(session, last, now=2000.0)
    assert session.to_dict() == before
    assert orp.Session.from_dict(before).to_dict() == before


def test_step_latency_gate() -> None:
    """``step()`` p99 stays under the 500 microsecond budget on a 40-node graph."""
    builder = orp.GraphBuilder("wide", version="1.0.0", entry="n0")
    builder.slots(*(orp.Slot.int(f"x{i}") for i in range(39)))
    for i in range(39):
        builder.ask(f"n{i}", speech="Say a number.", slots=[f"x{i}"]).go(f"n{i + 1}")
    builder.terminal("n39")
    engine = orp.Engine(builder.freeze(), renderer=orp.renderers.XmlRenderer(),
                        resolvers=orp.ResolverRegistry())
    session = engine.start("s", now=0.0).session
    event = orp.SlotUpdate("x0", 1)

    def p99() -> float:
        samples = []
        for _ in range(500):
            started = time.perf_counter()
            engine.step(session, event, now=1.0)
            samples.append(time.perf_counter() - started)
        samples.sort()
        return samples[int(len(samples) * 0.99) - 1]

    p99()  # warm up
    # Best of three, so one scheduling hiccup on a shared machine does not fail the build.
    assert min(p99(), p99(), p99()) < 0.0005
