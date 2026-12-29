"""The slot-filling tool the model calls, generated from the slot declarations.

The list of slot names and value formats is never written by hand. The tool takes one
object whose properties are the slots; the model fills those it heard, so one model turn maps to
one ``SlotBatch``. It is declared once when the session opens and never changes, which is the
only arrangement speech-to-speech models allow.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from orpheus_graph.errors import ReservedFeatureError
from orpheus_graph.graph.model import Graph
from orpheus_graph.graph.slot import Slot
from orpheus_graph.runtime.events import SlotBatch, SlotUpdate
from orpheus_graph.types import SlotType

DEFAULT_TOOL_NAME = "report_slots"
PROVIDERS = ("gemini",)

_GEMINI_TYPES = {
    SlotType.BOOL: "BOOLEAN", SlotType.INT: "INTEGER", SlotType.FLOAT: "NUMBER",
    SlotType.STR: "STRING", SlotType.ENUM: "STRING", SlotType.DATE: "STRING",
    SlotType.TIME: "STRING", SlotType.DURATION: "NUMBER", SlotType.PHONE: "STRING",
    SlotType.LIST: "ARRAY",
}
_HINTS = {SlotType.DATE: "written YYYY-MM-DD", SlotType.TIME: "written HH:MM",
          SlotType.DURATION: "in seconds"}


def _gemini_property(slot: Slot) -> dict[str, Any]:
    kind = _GEMINI_TYPES.get(slot.type)
    if kind is None:  # json: any shape; describe it as text the model should fill with JSON
        prop: dict[str, Any] = {"type": "STRING"}
    else:
        prop = {"type": kind}
    if kind == "ARRAY":
        prop["items"] = {"type": "STRING"}
    if slot.choices:
        prop["enum"] = list(slot.choices)
    hint = _HINTS.get(slot.type)
    description = slot.describe()
    prop["description"] = f"{description}; {hint}" if hint else description
    return prop


def slot_tool(
    graph: Graph, provider: str = "gemini", name: str = DEFAULT_TOOL_NAME
) -> dict[str, Any]:
    """The tool declaration for ``provider`` (only ``gemini`` is built in 0.1)."""
    if provider not in PROVIDERS:
        raise ReservedFeatureError(
            f"tool schema provider {provider!r} is not built yet; "
            f"available: {', '.join(PROVIDERS)}")
    properties = {slot.name: _gemini_property(slot) for slot in graph.slots.values()
                  if not slot.is_derived}
    return {
        "name": name,
        "description": ("Report facts the caller has just told you. Include only the values they "
                        "actually said in this turn. The result says what to do next."),
        "parameters": {"type": "OBJECT", "properties": properties},
    }


def batch_from_args(args: Mapping[str, Any], event_id: str | None = None) -> SlotBatch:
    """Turn the model's tool arguments into one ``SlotBatch``. Empty values are left out."""
    return SlotBatch(
        [SlotUpdate(name, value) for name, value in args.items() if value is not None],
        event_id=event_id)
