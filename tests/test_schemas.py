"""Conformance: shared condition vectors, and the JSON schemas against real output."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

import orpheus_graph as orp
from orpheus_graph.graph import codec
from orpheus_graph.graph.condition import evaluate
from tests.conftest import make_booking_builder, make_engine

SCHEMA = Path(__file__).resolve().parent.parent / "schemas"


def _load(name: str) -> Any:
    return json.loads((SCHEMA / name).read_text())


VECTORS = _load("condition_vectors.v1.json")


class _Env:
    def __init__(self, values: dict[str, Any]) -> None:
        self.values = values

    def lookup(self, name: str) -> Any:
        return self.values.get(name)

    def call_function(self, name: str) -> Any:
        raise AssertionError("the vectors use no named functions")

    def is_sensitive(self, name: str) -> bool:
        return False


@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda v: v["name"])
def test_condition_vector(vector: dict[str, Any]) -> None:
    assert evaluate(vector["expr"], _Env(VECTORS["env"])) is vector["expected"]


def test_schemas_are_valid_json_schema() -> None:
    for name in ("graph.v1.json", "session.v1.json", "trace.v1.json"):
        jsonschema.Draft202012Validator.check_schema(_load(name))


def test_graph_schema_accepts_a_real_graph_and_rejects_unknown_keys() -> None:
    schema = _load("graph.v1.json")
    data = codec.graph_to_dict(make_booking_builder().freeze())
    jsonschema.validate(data, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**data, "typo_key": 1}, schema)
    bad = json.loads(json.dumps(data))
    bad["nodes"]["intro"]["edges"][0]["tooo"] = "x"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, schema)


def test_session_and_trace_schemas_accept_real_output() -> None:
    engine = make_engine(make_booking_builder().freeze())
    result = engine.start("s", context={"name": "Sam"}, now=1.0)
    for event in (orp.SlotUpdate("is_right_person", True), orp.SlotUpdate("party_size", 4),
                  orp.SlotUpdate("can_talk", False), orp.NoResponse(5.0)):
        result = engine.step(result.session, event, now=2.0)
        jsonschema.validate(json.loads(json.dumps(result.session.to_dict())),
                            _load("session.v1.json"))
        jsonschema.validate(json.loads(json.dumps(result.trace.to_dict())),
                            _load("trace.v1.json"))


def test_session_schema_rejects_an_extra_runtime_key() -> None:
    engine = make_engine(make_booking_builder().freeze())
    data = engine.start("s", context={"name": "Sam"}, now=1.0).session.to_dict()
    data["runtime"]["surprise"] = 1
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(data, _load("session.v1.json"))
