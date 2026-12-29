"""Class-based authoring: it must compile to exactly what the builder produces."""

from __future__ import annotations

import importlib
import json

import pytest

import orpheus_graph as orp
from orpheus_graph import Ask, Bool, Choice, Finish, Int, Interrupt, Say, Str, hook
from tests.conftest import make_booking_builder


def test_class_flow_equals_the_builder_graph() -> None:
    flow = importlib.import_module("examples.03_table_booking.flow").TableBooking
    expected = make_booking_builder().freeze().to_dict()
    expected = json.loads(json.dumps(expected).replace('"party_size": {"kind"', '"ask_size": {"kind"')
                          .replace('"to": "party_size"', '"to": "ask_size"'))
    actual = flow.graph.to_dict()
    assert actual.pop("name") == "table_booking"
    expected.pop("name")
    assert actual == expected


def test_names_come_from_attributes_and_the_graph_is_frozen_at_class_creation() -> None:
    class Tiny(orp.Flow):
        n = Int(min=1)
        ask = Ask("How many?", slot=n)
        done = Finish("completed")
        ask.go(done, when=n >= 1)

    assert isinstance(Tiny.graph, orp.Graph)
    assert Tiny.graph.name == "tiny" and Tiny.graph.entry == "ask"
    assert list(Tiny.graph.slots) == ["n"]
    assert Tiny.graph.nodes["ask"].edges[0].when.expr == {">=": [{"var": "n"}, 1]}


def test_snake_case_name_and_settings() -> None:
    class SupportTriage(orp.Flow, version="2.1.0", max_hops=10):
        a = Say("hi")
        b = Finish()
        a >> b

    assert (SupportTriage.graph.name, SupportTriage.graph.version) == ("support_triage", "2.1.0")
    assert SupportTriage.graph.max_hops == 10


def test_entry_alias_does_not_rename_the_step() -> None:
    class Flowy(orp.Flow):
        first = Say("one")
        second = Say("two")
        done = Finish()
        entry = second
        first >> done
        second >> first

    assert Flowy.graph.entry == "second" and "entry" not in Flowy.graph.nodes


def test_chained_arrows_and_otherwise_and_choice_slots() -> None:
    class Chain(orp.Flow):
        level = Choice(["low", "high"])
        a = Ask("level?", slot=level)
        b = Say("high")
        c = Say("low")
        done = Finish()
        a.go(b, when=level == "high").otherwise(c)
        b >> done
        c >> done

    graph = Chain.graph
    assert graph.slots["level"].choices == ("low", "high")
    assert graph.nodes["a"].otherwise == "c"


def test_interrupt_resume_and_hook_are_collected() -> None:
    seen: list[str] = []

    class Helper(orp.Flow):
        urgent = Bool()
        n = Int()
        ask = Ask("n?", slot=n)
        help = Say("help is coming")
        back = orp.GoBack()
        done = Finish()
        ask >> done
        help >> back
        rule = Interrupt(when=urgent.is_(True), to=help, resume=True)

        @hook("on_enter")
        @staticmethod
        def note(ctx: orp.HookContext) -> None:
            seen.append(ctx.node_id)

    call = Helper.call("s")
    call.fill(urgent=True)
    assert call.node == "ask" and "help" in seen        # went to help, came back to ask
    assert Helper.graph.interceptors[0].return_to is orp.Return.CALLER


def test_call_starts_a_dialogue_with_context() -> None:
    class Greet(orp.Flow):
        name_ok = Bool()
        hello = Ask("Hello {name}, is that right?", slot=name_ok)
        done = Finish()
        hello >> done

    call = Greet.call("c1", name="Asha")
    assert "Asha" in call.prompt.text  # type: ignore[union-attr]


def test_a_step_that_was_never_assigned_is_reported() -> None:
    with pytest.raises(orp.GraphBuildError, match="not assigned"):
        class Bad(orp.Flow):
            a = Say("hi")
            a.go(Say("orphan"))


def test_validator_errors_surface_at_class_creation() -> None:
    with pytest.raises(orp.GraphValidationError, match="edge-target-missing"):
        class Broken(orp.Flow):
            a = Say("hi")
            a.go("nowhere")


def test_empty_flow_and_unknown_settings_are_refused() -> None:
    with pytest.raises(orp.GraphBuildError, match="no steps"):
        class Empty(orp.Flow):
            x = Str()

    with pytest.raises(TypeError, match="unknown flow setting"):
        class Odd(orp.Flow, colour="red"):  # type: ignore[call-arg]
            a = Finish()
