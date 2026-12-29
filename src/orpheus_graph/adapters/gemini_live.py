"""Glue between a Gemini Live session and Orpheus. About a hundred lines on purpose.

It depends on no Google package: it produces the plain dictionaries a Live session is configured
with, and turns the session's callbacks into events for a :class:`Runner`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from orpheus_graph.graph.model import Graph
from orpheus_graph.host.runner import Runner
from orpheus_graph.runtime.events import (
    Aborted,
    Resumed,
    SpeechCompleted,
    SpeechInterrupted,
    UserTurn,
)
from orpheus_graph.runtime.result import StepResult
from orpheus_graph.tool_schemas import DEFAULT_TOOL_NAME, batch_from_args, slot_tool


class GeminiLiveAdapter:
    """Connects one graph to Gemini Live through a runner."""

    def __init__(self, runner: Runner, graph_name: str, tool_name: str = DEFAULT_TOOL_NAME) -> None:
        self.runner = runner
        self.graph_name = graph_name
        self.tool_name = tool_name

    def config(self, graph: Graph, persona: str = "") -> dict[str, Any]:
        """What to open the Live session with. The tool is declared once and never changes."""
        renderer = self.runner.engine_options["renderer"]
        instruction = "\n\n".join(p for p in (persona, renderer.system_preamble(graph)) if p)
        return {
            "system_instruction": instruction,
            "tools": [{"function_declarations": [slot_tool(graph, "gemini", self.tool_name)]}],
        }

    def open(self, session_id: str, context: Mapping[str, Any] | None = None) -> StepResult:
        """Start the session. Send ``result.prompt`` to the model as the first instruction."""
        return self.runner.start(self.graph_name, session_id, context=context)

    def on_tool_call(
        self, session_id: str, call_id: str, args: Mapping[str, Any]
    ) -> dict[str, Any]:
        """The model reported slot values. Returns the tool response to send back.

        The next instruction travels in the same response, so the model has it in one round trip.
        """
        result = self.runner.dispatch(session_id, batch_from_args(args, event_id=call_id))
        return self.response(result)

    @staticmethod
    def response(result: StepResult) -> dict[str, Any]:
        reply: dict[str, Any] = {"result": result.tool_response}
        if result.inject and result.prompt is not None:
            reply["next_instruction"] = str(result.prompt)
        reply["ended"] = result.session.ended
        return reply

    def on_speech_finished(self, session_id: str, node: str) -> StepResult:
        return self.runner.dispatch(session_id, SpeechCompleted(node))

    def on_interrupted(self, session_id: str, node: str) -> StepResult:
        return self.runner.dispatch(session_id, SpeechInterrupted(node))

    def on_user_turn(self, session_id: str, text: str = "") -> StepResult:
        """The caller spoke and the model reported nothing."""
        return self.runner.dispatch(session_id, UserTurn(text))

    def on_reconnect(self, session_id: str) -> StepResult:
        """The connection came back; send ``result.prompt`` (a resume summary) to the model."""
        return self.runner.dispatch(session_id, Resumed())

    def on_disconnect(self, session_id: str, reason: str = "caller_hung_up") -> StepResult:
        return self.runner.dispatch(session_id, Aborted(reason))
