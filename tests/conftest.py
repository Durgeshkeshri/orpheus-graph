"""Shared fixtures: a small invented table-booking graph."""

from __future__ import annotations

import pytest
from hypothesis.configuration import set_hypothesis_home_dir

import orpheus_graph as orp
from orpheus_graph import K, S

# Keep Hypothesis data with the other tool caches instead of a .hypothesis/ folder in the root.
set_hypothesis_home_dir(".cache/hypothesis")


def make_booking_builder() -> orp.GraphBuilder:
    builder = orp.GraphBuilder("booking", version="1.0.0", entry="greeting")
    builder.constants(max_party=8)
    builder.slots(
        orp.Slot.bool("is_right_person"),
        orp.Slot.bool("can_talk"),
        orp.Slot.int("party_size", min=1, max=40, rejection_message="Please tell me the number."),
        orp.Slot.date("date"),
        orp.Slot.str("callback_time"),
    )
    builder.ask("greeting", speech="Hello, am I speaking with {name}?",
                slots=["is_right_person"]) \
        .go("intro", when=S("is_right_person").is_(True)) \
        .go("wrong_person", when=S("is_right_person").is_(False), end_reason="wrong_person")
    builder.say("intro", speech="I'm calling about your table booking.").go("party_size")
    builder.ask("party_size", speech="How many people is it for?", slots=["party_size"],
                optional_slots=["date"], retry_speech="Sorry, how many?", max_retries=2,
                retries_exhausted=orp.Goto("unclear")) \
        .go("large_group", when=S("party_size") > K("max_party"),
            end_reason="too_large_for_phone", direct_only=True) \
        .go("pick_date", when=S("party_size") <= K("max_party"))
    builder.ask("pick_date", speech="Which date would you like?", slots=["date"]) \
        .go("confirmed", end_reason="completed")
    builder.say("confirmed", speech="You're booked for {date}. Goodbye.",
                wait_for_speech=True).go("end")
    builder.say("wrong_person", speech="Sorry to have troubled you. Goodbye.",
                wait_for_speech=True).go("end")
    builder.say("unclear", speech="Let me pass you to a colleague.",
                wait_for_speech=True).go("to_staff")
    builder.say("large_group", speech="For a group that size I'll pass you to our events team.",
                wait_for_speech=True).go("to_staff")
    builder.ask("callback_ask", speech="When would be a better time to call?",
                slots=["callback_time"], tags=["closing"]).go("callback_bye")
    builder.say("callback_bye", speech="We'll call you {callback_time}. Goodbye.",
                wait_for_speech=True, tags=["closing"]).go("end")
    builder.terminal("end")
    builder.terminal("to_staff", end_reason="handoff",
                     signals=[orp.Signal("handoff", slots=["party_size", "date"])])
    builder.interceptor("busy", when=S("can_talk").is_(False), to="callback_ask",
                        scope=orp.Scope(exclude_tags=["closing"], require_slots=["is_right_person"]),
                        end_reason="callback_requested")
    builder.outcomes({"completed": "Booked", "callback_*": "Callback",
                      "too_large_*": "Handed To Staff", "handoff": "Handed To Staff",
                      "wrong_person": "Wrong Person", "caller_hung_up": "Dropped"},
                     default="Unknown")
    return builder


@pytest.fixture
def booking_builder() -> orp.GraphBuilder:
    return make_booking_builder()


@pytest.fixture
def booking() -> orp.Graph:
    return make_booking_builder().freeze()


def make_engine(graph: orp.Graph, **kwargs: object) -> orp.Engine:
    """An engine for the booking graph, with the resolvers it needs."""
    resolvers = kwargs.pop("resolvers", None)
    if resolvers is None:
        resolvers = orp.ResolverRegistry()
        resolvers.context("name")
        resolvers.slot("date")
        resolvers.slot("callback_time")
    return orp.Engine(graph, renderer=orp.renderers.XmlRenderer(), resolvers=resolvers,  # type: ignore[arg-type]
                      **kwargs)  # type: ignore[arg-type]


@pytest.fixture
def engine(booking: orp.Graph) -> orp.Engine:
    return make_engine(booking)


class Clock:
    """A tiny manual clock for tests."""

    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def tick(self, seconds: float = 1.0) -> float:
        self.t += seconds
        return self.t


@pytest.fixture
def clock() -> Clock:
    return Clock()
