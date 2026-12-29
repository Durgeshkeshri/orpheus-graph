"""The graph viewer: its data, its local server and the wording of conditions."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

import orpheus_graph as orp
from orpheus_graph.graph.condition import render
from orpheus_graph.ui import graph_view, make_server
from tests.conftest import make_booking_builder


def test_view_describes_nodes_edges_rules_and_findings(booking: orp.Graph) -> None:
    view = graph_view(booking)
    assert view["entry"] == "greeting" and len(view["nodes"]) == 12
    kinds = {n["id"]: n["kind"] for n in view["nodes"]}
    assert kinds["greeting"] == "ask" and kinds["end"] == "terminal"
    ask = next(n for n in view["nodes"] if n["id"] == "party_size")
    assert ask["slots"] == ["party_size"] and ask["max_retries"] == 2
    assert ask["speech"] == "How many people is it for?"
    assert ask["on_exhausted"] == {"action": "goto", "node": "unclear"}
    edges = {(e["from"], e["to"]): e for e in view["edges"]}
    assert edges["party_size", "large_group"]["when"] == "party_size > max_party"
    assert edges["party_size", "large_group"]["direct_only"] is True
    assert edges["party_size", "unclear"]["after_retries"] is True       # retries used up
    assert [r["id"] for r in view["rules"]] == ["busy"] and view["rules"][0]["to"] == "callback_ask"
    assert view["outcomes"][0] == ["completed", "Booked"]
    json.dumps(view)                                                  # fully JSON-ready


def test_view_includes_validator_findings() -> None:
    builder = make_booking_builder()
    builder.ask("orphan", speech="never reached", slots=["can_talk"]).go("end")
    view = graph_view(builder.build())
    assert any(f["code"] == "unreachable-node" or "reach" in f["code"] for f in view["findings"])


def test_conditions_read_in_plain_words() -> None:
    assert render({"===": [{"var": "ok"}, True]}) == "ok is true"
    assert render({"===": [{"var": "ok"}, False]}) == "ok is false"
    assert render({">": [{"var": "n"}, 8]}) == "n > 8"
    assert render(True) == "always" and render(False) == "never"


@contextmanager
def running(load) -> Iterator[str]:  # type: ignore[no-untyped-def]
    server = make_server(load, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _get(url: str) -> tuple[int, str, bytes]:
    try:
        with urllib.request.urlopen(url) as response:
            return response.status, response.headers["Content-Type"], response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers["Content-Type"], error.read()


def test_server_serves_the_page_and_the_graph_and_nothing_else(booking: orp.Graph) -> None:
    with running(lambda: booking) as base:
        status, kind, page = _get(base + "/")
        assert status == 200 and kind.startswith("text/html") and b"Orpheus graph" in page
        status, kind, body = _get(base + "/graph.json")
        assert status == 200 and kind == "application/json"
        assert json.loads(body)["name"] == "booking"
        assert _get(base + "/../../etc/passwd")[0] == 404
        assert _get(base + "/anything-else")[0] == 404


def test_server_listens_on_this_machine_only(booking: orp.Graph) -> None:
    server = make_server(lambda: booking, 0)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()


def test_server_rereads_the_graph_and_reports_a_broken_one(booking: orp.Graph) -> None:
    state = {"broken": False}

    def load() -> orp.Graph:
        if state["broken"]:
            raise orp.LoadError("the file has a typo")
        return booking

    with running(load) as base:
        assert _get(base + "/graph.json")[0] == 200
        state["broken"] = True
        status, _, body = _get(base + "/graph.json")
        assert status == 422 and "typo" in json.loads(body)["error"]
        state["broken"] = False
        assert _get(base + "/graph.json")[0] == 200            # recovers without a restart


def test_cli_ui_resolves_a_flow_class_and_rejects_other_things() -> None:
    from orpheus_graph.cli import _flow_graph

    graph = _flow_graph("examples.03_table_booking.flow:TableBooking")
    assert graph.name == "table_booking"
    with pytest.raises(orp.OrpheusError, match="not a Flow class"):
        _flow_graph("orpheus_graph:__name__")
