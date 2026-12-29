"""One simulated call: an Orpheus-driven agent talks to a persona-driven customer.

``VoiceCall`` only moves audio, transcripts and tool calls between two Live sessions. It is given
the sessions, so it does not know how they were opened and can be tested with fakes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from google.genai import types

from orpheus_graph.adapters.gemini_live import GeminiLiveAdapter
from orpheus_graph.host import Runner

from .audio import Transcript, resample
from .scenario import Scenario

OUT_HZ, IN_HZ = 24000, 16000                 # Live speaks at 24 kHz and listens at 16 kHz
SILENCE = b"\x00" * (IN_HZ * 2 * 3 // 2)      # 1.5 s: lets the listener see the turn end
SHUTDOWN_GRACE_S = 0.5


class LiveSession(Protocol):
    """The part of a Gemini Live session this example uses."""

    def receive(self) -> Any: ...
    async def send_realtime_input(self, **kwargs: Any) -> None: ...
    async def send_tool_response(self, **kwargs: Any) -> None: ...


def _pcm(data: bytes) -> types.Blob:
    return types.Blob(data=data, mime_type=f"audio/pcm;rate={IN_HZ}")


async def _send_silence(session: LiveSession) -> None:
    await session.send_realtime_input(audio=_pcm(SILENCE))


class VoiceCall:
    def __init__(self, runner: Runner, adapter: GeminiLiveAdapter, session_id: str,
                 scenario: Scenario, agent: LiveSession, customer: LiveSession,
                 max_seconds: float) -> None:
        self.runner = runner
        self.adapter = adapter
        self.session_id = session_id
        self.scenario = scenario
        self.agent = agent
        self.customer = customer
        self.max_seconds = max_seconds
        self.transcript = Transcript()
        self._done = asyncio.Event()
        self._twisted = False
        self._agent_spoke = False             # did the agent's current turn carry audio?

    async def run(self) -> Transcript:
        first = self.adapter.open(self.session_id, {"name": self.scenario.customer_name})
        self.transcript.note("orpheus", f"start at node {first.node}")
        await self.agent.send_realtime_input(text=str(first.prompt))   # Orpheus' first instruction

        tasks = [asyncio.create_task(coro) for coro in (
            self._pump(self.agent, "agent", self.customer, self._on_agent_message,
                       self._on_agent_turn_end),
            self._pump(self.customer, "customer", self.agent),
            self._watchdog(),
        )]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        self._done.set()
        await asyncio.sleep(SHUTDOWN_GRACE_S)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

        session = self.runner.store.load(self.session_id)
        self.transcript.note("orpheus", f"final node {session.node}; slots {dict(session.slots)}")
        return self.transcript

    async def _pump(self, source: LiveSession, role: str, listener: LiveSession,
                    on_message: Callable[[Any], Awaitable[None]] | None = None,
                    on_turn_end: Callable[[], Awaitable[None]] | None = None) -> None:
        """Pass what ``source`` says to ``listener`` and write it in the transcript."""
        while not self._done.is_set():
            async for msg in source.receive():
                content = msg.server_content
                if msg.data:
                    heard = resample(msg.data, OUT_HZ, IN_HZ)
                    await listener.send_realtime_input(audio=_pcm(heard))
                if content and content.output_transcription:
                    self.transcript.add(role, content.output_transcription.text or "")
                if on_message:
                    await on_message(msg)
                if content and content.turn_complete:
                    await _send_silence(listener)
                    if on_turn_end:
                        await on_turn_end()
                if self._done.is_set():
                    return

    async def _on_agent_message(self, msg: Any) -> None:
        self._agent_spoke = self._agent_spoke or bool(msg.data)
        for call in (msg.tool_call.function_calls if msg.tool_call else []):
            args = dict(call.args or {})
            reply = self.adapter.on_tool_call(self.session_id, call.id, args)
            self.transcript.note("orpheus", f"tool {args} -> {reply['result']}")
            await self.agent.send_tool_response(function_responses=[
                types.FunctionResponse(id=call.id, name=call.name, response=reply)])
            await self._apply_twist()

    async def _on_agent_turn_end(self) -> None:
        session = self.runner.store.load(self.session_id)
        # A turn that only carried a tool call has not said the node's words yet.
        if session.runtime.awaiting_speech and self._agent_spoke:
            self.adapter.on_speech_finished(self.session_id, session.node)
            session = self.runner.store.load(self.session_id)
        self._agent_spoke = False
        if session.ended:
            self.transcript.note("orpheus", f"call ended: {session.runtime.outcome} "
                                            f"({session.runtime.end_reason})")
            self._done.set()

    async def _apply_twist(self) -> None:
        """Dynamic prompt: nudge the customer when the flow reaches the scenario's node."""
        twist = self.scenario.twist
        if twist is None or self._twisted:
            return
        if self.runner.store.load(self.session_id).node == twist.when_node:
            self._twisted = True
            self.transcript.note("director", f"to customer: {twist.say}")
            await self.customer.send_realtime_input(text=f"(Private note to you) {twist.say}")

    async def _watchdog(self) -> None:
        try:
            await asyncio.wait_for(self._done.wait(), self.max_seconds)
        except TimeoutError:
            self.transcript.note("orpheus", f"stopped after {self.max_seconds:g}s")
            self._done.set()
