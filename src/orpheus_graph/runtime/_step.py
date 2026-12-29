"""One step of the engine: the algorithm behind ``Engine.step`` (private).

A ``_Step`` works on a copy of the session, so a step that raises produces nothing.
Use ``Engine`` to start or step a session.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from orpheus_graph.errors import (
    ConditionError,
    HookError,
    HopLimitError,
    OrpheusError,
    PlaceholderError,
    RetriesExhaustedError,
    SessionError,
    StuckError,
)
from orpheus_graph.graph.condition import (
    CONSTANT_PREFIX,
    CONTEXT_PREFIX,
    RUNTIME_PREFIX,
    evaluate,
    render,
)
from orpheus_graph.graph.content import fill
from orpheus_graph.graph.node import Edge, Node
from orpheus_graph.graph.slot import check_builtin
from orpheus_graph.protocols import ResolvedNode, SlotSpec
from orpheus_graph.runtime.actions import Action, Emit, End, Persist, Speak
from orpheus_graph.runtime.events import (
    Aborted,
    Event,
    ExternalEvent,
    NoResponse,
    Resumed,
    SlotBatch,
    SlotUpdate,
    SpeechCompleted,
    SpeechInterrupted,
    TimerFired,
    UserTurn,
)
from orpheus_graph.runtime.hooks import HookContext
from orpheus_graph.runtime.result import PromptPayload, StepResult
from orpheus_graph.runtime.session import RECENT_EVENTS, Runtime, Session, SlotRecord
from orpheus_graph.runtime.trace import REDACTED, Trace
from orpheus_graph.types import (
    OBSERVE_ONLY_HOOKS,
    BatchMode,
    Correction,
    Fail,
    Frame,
    Goto,
    NodeKind,
    Phase,
    Prefilled,
    Proceed,
    Return,
    SkipEdge,
    SlotAcceptance,
    Source,
    StepStatus,
)

if TYPE_CHECKING:
    from orpheus_graph.runtime.engine import Engine


class _Reroute(Exception):  # noqa: N818 - internal control flow, never leaves the engine
    """Raised by the error policy ``Goto``: abandon the work in progress, go to a fallback."""

    def __init__(self, node: str) -> None:
        super().__init__(node)
        self.node = node


class _Env:
    """What the condition evaluator reads: the working session and the graph."""

    def __init__(self, step: _Step) -> None:
        self.step = step

    def lookup(self, name: str) -> Any:
        step = self.step
        if name.startswith(CONTEXT_PREFIX):
            return step.session.context.get(name[len(CONTEXT_PREFIX):])
        if name.startswith(CONSTANT_PREFIX):
            return step.graph.constants.get(name[len(CONSTANT_PREFIX):])
        if name.startswith(RUNTIME_PREFIX):
            return self._runtime(name[len(RUNTIME_PREFIX):])
        return step.session.slots.get(name)

    def _runtime(self, fact: str) -> Any:
        runtime = self.step.session.runtime
        if fact == "attempts":
            return runtime.attempts
        if fact == "previous_node":
            return runtime.previous_node
        if fact == "node_elapsed_s":
            if runtime.node_entered_at is None:
                return 0.0
            return max(0.0, self.step.now - runtime.node_entered_at)
        if fact.startswith("visits."):
            return runtime.visits.get(fact[len("visits."):], 0)
        raise ConditionError(f"unknown runtime fact {fact!r}")

    def call_function(self, name: str) -> Any:
        function = self.step.graph.functions.get("condition", name)
        try:
            return function(self.step.view())
        except Exception as exc:
            raise ConditionError(f"condition function {name!r} raised {exc!r}") from exc

    def is_sensitive(self, name: str) -> bool:
        if name.startswith(CONTEXT_PREFIX):
            return name[len(CONTEXT_PREFIX):] in self.step.graph.sensitive_context
        if name.startswith((CONSTANT_PREFIX, RUNTIME_PREFIX)):
            return False
        return self.step.graph.is_sensitive(name)


class _Step:
    """The state of one step in progress. Works on a copy of the session."""

    def __init__(self, engine: Engine, session: Session, event: Event | None, now: float) -> None:
        self.engine = engine
        self.graph = engine.graph
        self.session = session
        self.event = event
        self.now = now
        self.step_no = session.runtime.step_seq + 1
        self.env = _Env(self)
        self.trace = Trace(session_id=session.id, step_seq=self.step_no, at=now,
                           event=self._redacted(event))
        self.emits: list[Emit] = []
        self.passed: list[str] = []
        self.items: list[tuple[str, str, Any]] = []
        self.notes: list[str] = []
        self.written: set[str] = set()
        self.filled: list[tuple[str, Any]] = []
        self.rejections: list[tuple[str, Any, str]] = []
        self.fired: set[str] = set()
        self.moved = False
        self.hops = 0
        self.fresh = False
        self.stay = False
        self.retry_due = False
        self.resumed = False
        self.resume_render = False
        self.stuck = False
        self.rewind_to: str | None = None
        self.aborted = False
        self.user_turn = False
        self.in_fallback = False
        self.in_error_hook = False

    # == small utilities ================================================================

    def view(self) -> Any:
        return self.session.view(self.engine.services)

    @property
    def runtime(self) -> Runtime:
        return self.session.runtime

    def node(self) -> Node | None:
        current = self.runtime.current_node
        return self.graph.nodes[current] if current is not None else None

    def _redacted(self, event: Event | None) -> Any:
        graph = self.engine.graph
        if isinstance(event, SlotUpdate) and graph.is_sensitive(event.name):
            return SlotUpdate(event.name, REDACTED, event.confidence, event.source,
                              event_id=event.event_id)
        if isinstance(event, SlotBatch):
            return SlotBatch(
                [self._redacted(u) for u in event.updates], event_id=event.event_id)
        return event

    def shown(self, name: str, value: Any) -> str:
        if self.graph.is_sensitive(name):
            return REDACTED
        if value is None:
            return "empty"
        return value if isinstance(value, str) else json.dumps(value, default=str)

    # == hooks ==========================================================================

    def fire(self, hook: str, node: Node | None, **args: Any) -> None:
        """Run the hooks registered under ``hook``: node-level first, then graph-level."""
        names: list[str] = []
        if node is not None:
            names.extend(node.hooks.get(hook))
        names.extend(self.graph.hooks.get(hook))
        observe = hook in OBSERVE_ONLY_HOOKS
        for name in names:
            function = self.graph.functions.get("hook", name)
            context = HookContext(
                hook=hook, function=name, session=self.view(), node=node, graph=self.graph,
                services=self.engine.services,
                scratch=self.session.scratch if not observe else dict(self.session.scratch),
                args=args,
                write=None if observe else self._hook_write,
                emit=None if observe else self._hook_emit,
            )
            self.trace.hooks.append(f"{hook}:{name}")
            try:
                function(context)
            except OrpheusError as exc:
                self.fail(exc, f"hook {name}")
            except Exception as exc:
                self.fail(HookError(f"hook {name!r} ({hook}) raised {exc!r}", hook=name,
                                    node=node.id if node else None), f"hook {name}")

    def _hook_write(self, function: str, name: str, value: Any, confidence: float | None) -> None:
        outcome = self.write_slot(name, value, confidence, Source.HOOK, hook=function)
        if outcome != "accepted":
            raise HookError(f"hook {function!r} wrote an invalid value to slot {name!r}",
                            hook=function, slot=name)

    def _hook_emit(self, name: str, payload: Mapping[str, Any]) -> None:
        self.emits.append(Emit(name, payload))

    # == errors =========================================================================

    def fail(self, exc: OrpheusError, where: str) -> None:
        """Apply the graph's error policy. Always raises."""
        self.trace.errors.append(f"{where}: {exc}")
        if not self.in_error_hook:
            self.in_error_hook = True
            try:
                self.fire("on_error", self.node(), error=exc, where=where)
            except Exception:  # noqa: BLE001 - an observer must not hide the original error
                pass
            finally:
                self.in_error_hook = False
        policy = self.graph.error_policy
        if isinstance(policy, Goto) and not self.in_fallback and policy.node in self.graph.nodes:
            self.in_fallback = True
            raise _Reroute(policy.node) from exc
        raise exc

    # == slots =================================================================

    def write_slot(
        self, name: str, raw: Any, confidence: float | None, source: Source,
        hook: str | None = None,
    ) -> str:
        """Normalise, validate and write one value. Returns accepted, rejected or ignored."""
        graph = self.graph
        slot = graph.slots.get(name)
        node = self.node()
        if slot is None:
            return self._reject(name, raw, f"{name} is not a known slot", source)
        if source is not Source.HOOK and graph.slot_acceptance is SlotAcceptance.NODE_ONLY \
                and (node is None or name not in node.accepts()):
            return self._reject(name, raw, f"{name} is not being asked right now", source)
        if raw is None:
            if name in self.session.slots:
                self._record(name, None, confidence, source, node)
                del self.session.slots[name]
                self.written.add(name)
                self._item(source, "accepted", name, None)
                self.trace.slot_writes.append((name, None, "cleared", source.value))
            return "accepted"
        try:
            value = graph.functions.get("normalizer", slot.normalizer_name)(raw)
            value = check_builtin(slot, value)
        except ValueError as exc:
            return self._reject(name, raw, slot.rejection_message or f"{name} {exc}", source)
        except OrpheusError:
            raise
        except Exception as exc:
            raise HookError(f"normalizer {slot.normalizer_name!r} raised {exc!r}",
                            hook=slot.normalizer_name, slot=name) from exc
        for validator in slot.validators:
            try:
                problem = graph.functions.get("validator", validator)(value, self.view())
            except OrpheusError:
                raise
            except Exception as exc:
                raise HookError(f"validator {validator!r} raised {exc!r}", hook=validator,
                                slot=name) from exc
            if problem:
                return self._reject(name, raw, slot.rejection_message or f"{name} {problem}",
                                    source)
        if slot.min_confidence is not None and confidence is not None \
                and confidence < slot.min_confidence:
            return self._reject(name, raw, slot.rejection_message or
                                f"{name} was not heard clearly enough", source)
        late = False
        if source is not Source.HOOK and name in self.session.slots \
                and (node is None or name not in node.accepts()):
            if slot.on_correction is Correction.IGNORE:
                self._item(source, "ignored", name, None)
                self.trace.slot_writes.append(
                    (name, self._trace_value(name, raw), "ignored", source.value))
                return "ignored"
            if slot.on_correction is Correction.REWIND and source is Source.MODEL:
                owner = self._owner_of(name)
                if owner is not None and not self.session.ended:
                    self.rewind_to = self.rewind_to or owner
                    node = self.graph.nodes[owner]  # the corrected value is the owner's answer
            late = True
        self._record(name, value, confidence, source, node)
        self.session.slots[name] = value
        self.written.add(name)
        self._item(source, "accepted", name, value)
        self.trace.slot_writes.append(
            (name, self._trace_value(name, value), "late_correction" if late else "accepted",
             source.value))
        if source is not Source.HOOK:
            self.filled.append((name, value))
        return "accepted"

    def _item(self, source: Source, kind: str, name: str, detail: Any) -> None:
        """Note a write for the model's ``tool_response``; hook writes are not the model's."""
        if source is not Source.HOOK:
            self.items.append((kind, name, detail))

    def _trace_value(self, name: str, value: Any) -> Any:
        return REDACTED if self.graph.is_sensitive(name) else value

    def _reject(self, name: str, raw: Any, message: str, source: Source) -> str:
        self.items.append(("rejected", name, message))
        self.rejections.append((name, raw, message))
        self.trace.slot_writes.append(
            (name, self._trace_value(name, raw), f"rejected: {message}", source.value))
        return "rejected"

    def _record(self, name: str, value: Any, confidence: float | None, source: Source,
                node: Node | None) -> None:
        asked = bool(node and node.kind is NodeKind.ASK and name in node.slots)
        records = self.session.history.setdefault(name, [])
        records.append(SlotRecord(value, confidence, source, node.id if node else None, asked,
                                  self.step_no, self.now))
        if len(records) > self.graph.max_slot_history:
            del records[: len(records) - self.graph.max_slot_history]

    def _owner_of(self, name: str) -> str | None:
        """The node that most recently asked for ``name``, if the session has been through it."""
        visited = {node for node, _ in self.runtime.path}
        for record in reversed(self.session.history.get(name, [])):
            if record.asked and record.node in visited:
                return record.node
        return None

    def _rewind(self, owner_id: str) -> None:
        """Go back to the node that asked for a corrected slot, so it routes on the new value."""
        runtime = self.runtime
        node = self.node()
        index = next((i for i in range(len(runtime.path) - 1, -1, -1)
                      if runtime.path[i][0] == owner_id), None)
        if node is None or node.id == owner_id or index is None:
            return
        if runtime.end_reason_pos is not None and runtime.end_reason_pos >= index:
            # the reason was set on leaving the owner (or later), so it belongs to the old route
            runtime.end_reason = runtime.outcome = runtime.end_reason_pos = None
        self.notes.append(f"a slot of {owner_id} was corrected; back to {owner_id}")
        self._move(owner_id, via="rewind")
        self.fresh = False  # the correction is the answer, not one volunteered earlier

    def _clear_slots(self, names: tuple[str, ...]) -> None:
        """Engine-made clears (revisit, re-ask): history is kept, interceptors are not woken."""
        node = self.node()
        for name in names:
            if name in self.session.slots:
                self._record(name, None, None, Source.DEFAULT, node)
                del self.session.slots[name]
            default = self.graph.slots[name].default if name in self.graph.slots else None
            if default is not None:
                self.session.slots[name] = default

    # == the step =======================================================================

    def run_start(self, initial: dict[str, Any]) -> StepResult:
        for slot in self.graph.slots.values():
            if slot.default is not None:
                self.session.slots[slot.name] = slot.default
        self._protected(lambda: self._start_body(initial))
        return self.finalize()

    def _start_body(self, initial: dict[str, Any]) -> None:
        for name, value in initial.items():
            if self.write_slot(name, value, None, Source.HOST) != "accepted":
                reason = self.rejections[-1][2] if self.rejections else "was not accepted"
                raise SessionError(f"initial value for slot {name!r}: {reason}", slot=name)
        self.items.clear()
        self.fire("on_session_start", None)
        self._move(self.graph.entry, via="start")
        self._settle()

    def run(self) -> StepResult:
        self._protected(self._body)
        return self.finalize()

    def _protected(self, body: Any) -> None:
        try:
            body()
        except _Reroute as reroute:
            self._reroute(reroute.node)

    def _reroute(self, target: str) -> None:
        try:
            self.notes.append(f"an error sent the session to {target}")
            self._move(target, via="error")
            self._settle()
        except _Reroute as again:  # pragma: no cover - in_fallback prevents a second reroute
            raise OrpheusError(f"error while handling an error (fallback {again.node!r})") from None

    def _body(self) -> None:
        event = self.event
        self.fire("before_step", self.node(), event=event)
        if isinstance(event, Aborted):
            self._abort(event.reason)
        elif isinstance(event, Resumed):
            self.runtime.resume_count += 1
            self.notes.append("resumed")
            self.resumed = True
            self.resume_render = True
        elif isinstance(event, SlotUpdate):
            self._cycle([event])
        elif isinstance(event, SlotBatch):
            self._batch(event)
        elif isinstance(event, ExternalEvent):
            self.fire("on_external", self.node(), name=event.name, payload=dict(event.payload))
            self._cycle([])
            if not self.written and not self.moved:
                self.notes.append(f"external event {event.name!r} changed nothing")
        elif isinstance(event, UserTurn):
            self.user_turn = True
            self._cycle([])
        elif isinstance(event, SpeechCompleted):
            self._speech_completed(event)
        elif isinstance(event, SpeechInterrupted):
            self.notes.append(f"speech of {event.node!r} was interrupted")
        elif isinstance(event, NoResponse):
            self.notes.append(f"silence for {event.elapsed_s:g}s noted")
        elif isinstance(event, TimerFired):
            self.notes.append(f"timer {event.id!r} noted")
        else:
            raise SessionError(f"unknown event type {type(event).__name__}")

    def _batch(self, batch: SlotBatch) -> None:
        if self.graph.batch_mode is BatchMode.SEQUENTIAL:
            for update in batch.updates:
                if self.session.ended:
                    self.notes.append(f"ignored {update.name}: the session had ended")
                    continue
                self.written = set()
                self._cycle([update])
        else:
            self._cycle(list(batch.updates))

    def _speech_completed(self, event: SpeechCompleted) -> None:
        runtime = self.runtime
        if runtime.current_node == event.node and runtime.awaiting_speech:
            runtime.awaiting_speech = False
            self._settle()
        else:
            self.notes.append(f"speech of {event.node!r} completed; nothing was waiting for it")

    # -- steps 4 to 11 for one group of values -------------------------------------------

    def _cycle(self, updates: list[SlotUpdate]) -> None:
        self.filled.clear()
        self.rejections.clear()
        for update in updates:
            self.write_slot(update.name, update.value, update.confidence, update.source)
        for name, value in self.filled:                                    # 6
            self.fire("on_slot_filled", self.node(), slot=name, value=value)
        for name, raw, why in list(self.rejections):
            self.fire("on_slot_rejected", self.node(), slot=name, raw=raw, why=why)
        self._count_attempt()                                              # 7
        if self.rewind_to is not None and not self.moved:
            self._rewind(self.rewind_to)
        self.rewind_to = None
        self._settle()                                                     # 8-11

    def _ready(self, node: Node) -> bool:
        return all(name in self.session.slots for name in node.slots)

    def _count_attempt(self) -> None:
        node = self.node()
        if node is None or node.kind is not NodeKind.ASK or self.session.ended:
            return
        own_rejection = any(name in node.accepts() for name, _, _ in self.rejections)
        if not (own_rejection or self.user_turn) or self._ready(node):
            return
        runtime = self.runtime
        runtime.attempts += 1
        limit = node.max_retries
        if limit is None or runtime.attempts <= limit:
            self.fire("on_retry", node, node_id=node.id, attempt=runtime.attempts)
            self.retry_due = True
            if self.user_turn:
                self.notes.append("no answer was recognised; ask again")
            return
        self.fire("on_retries_exhausted", node, node_id=node.id)
        policy = node.retries_exhausted
        if isinstance(policy, Goto):
            self._move(policy.node, via="retries_exhausted")
        elif isinstance(policy, Proceed):
            if not node.otherwise:
                self.fail(StuckError(f"node {node.id!r} ran out of retries and has no 'otherwise'",
                                     node=node.id), "retries")
            else:
                self._move(node.otherwise, via="retries_exhausted")
        elif isinstance(policy, Fail):
            self.fail(RetriesExhaustedError(
                f"node {node.id!r} ran out of retries ({limit})", node=node.id), "retries")

    # -- steps 8 to 11 ---------------------------------------------------------------------

    def _settle(self) -> None:
        while not self.session.ended:
            node = self.node()
            if node is None:
                return
            if self._intercept(node):
                if self.stay:
                    return
                continue
            if not self._local(node):
                return

    def _evaluate(self, expr: Any, what: str) -> bool:
        try:
            result = bool(evaluate(expr, self.env))
        except OrpheusError as exc:
            self.trace.evaluated.append((what, None, f"error: {exc}"))
            raise
        self.trace.evaluated.append((what, result, render(expr, self.env)))
        return result

    def _intercept(self, node: Node) -> bool:
        runtime = self.runtime
        for item in self.engine.interceptors:
            what = f"interceptor:{item.id}"
            if item.id in self.fired or (item.once and runtime.interceptors_fired.get(item.id)):
                continue
            triggers = self.engine.triggers[item.id]
            if not (self.written & triggers):
                if self.written:
                    self.trace.evaluated.append(
                        (what, None, "skipped: nothing it reads was written this step"))
                continue
            if not item.in_scope(node):
                self.trace.evaluated.append((what, None, f"skipped: {node.id} is out of scope"))
                continue
            missing = [s for s in item.scope.require_slots if s not in self.session.slots]
            if missing:
                self.trace.evaluated.append(
                    (what, None, f"skipped: {', '.join(missing)} not known yet"))
                continue
            if not item.stays and item.to == node.id:
                continue
            if item.return_to is Return.CALLER and len(runtime.return_stack) >= item.max_depth:
                self.trace.evaluated.append((what, None, "skipped: return stack is full"))
                continue
            try:
                result = self._evaluate(item.when.expr, what)
            except OrpheusError as exc:
                self._condition_failed(exc, what)
                continue
            if not result:
                continue
            self.fired.add(item.id)
            runtime.interceptors_fired[item.id] = runtime.interceptors_fired.get(item.id, 0) + 1
            self.fire("on_interceptor", node, interceptor=item.id)
            if item.end_reason:
                self._set_end_reason(item.end_reason)
            if item.stays:
                self.stay = True
                return True
            push = item.return_to is Return.CALLER
            assert isinstance(item.to, str)
            frame = Frame(node.id, runtime.attempts, runtime.awaiting_speech) if push else None
            self._move(item.to, frame=frame, via="interceptor")
            return True
        return False

    def _condition_failed(self, exc: OrpheusError, what: str) -> None:
        """A condition raised. ``SkipEdge`` carries on; every other policy applies as usual."""
        if isinstance(self.graph.error_policy, SkipEdge):
            self.trace.errors.append(f"{what}: {exc}")
            if not self.in_error_hook:
                self.in_error_hook = True
                try:
                    self.fire("on_error", self.node(), error=exc, where=what)
                finally:
                    self.in_error_hook = False
            return
        self.fail(exc, what)

    def _pick_edge(self, node: Node) -> Edge | None:
        for edge in node.ordered_edges:
            what = f"edge:{node.id}→{edge.to}"
            try:
                if self._evaluate(edge.when.expr, what):
                    return edge
            except OrpheusError as exc:
                self._condition_failed(exc, what)
        return None

    def _local(self, node: Node) -> bool:
        """Return True when the session moved (so the loop goes on)."""
        fresh, self.fresh = self.fresh, False
        kind = node.kind
        runtime = self.runtime
        if kind is NodeKind.RETURN:
            return self._return(node)
        if kind is NodeKind.ASK:
            if not self._ready(node):
                self._note_stop(node)
                return False
            if fresh:
                if node.when_prefilled is Prefilled.ASK:
                    self._clear_slots(node.slots)
                    self._note_stop(node)
                    return False
                edge = self._pick_edge(node)
                if edge is not None and edge.direct_only:
                    self.trace.evaluated.append(
                        (f"edge:{node.id}→{edge.to}", None,
                         "not taken: direct_only and the answer was volunteered earlier"))
                    self._clear_slots(node.slots)
                    self._note_stop(node)
                    return False
                return self._follow(node, edge)
        elif kind is NodeKind.SAY:
            if node.wait_for_speech and runtime.awaiting_speech:
                self._note_stop(node)
                return False
        elif kind is not NodeKind.DECIDE:
            return False
        return self._follow(node, self._pick_edge(node))

    def _follow(self, node: Node, edge: Edge | None) -> bool:
        if edge is not None:
            self._move(edge.to, edge=edge)
            return True
        if node.otherwise:
            self.trace.evaluated.append((f"otherwise:{node.id}→{node.otherwise}", True,
                                         "no edge matched; taking 'otherwise'"))
            self._move(node.otherwise, via="otherwise")
            return True
        return self._stuck(node)

    def _stuck(self, node: Node) -> bool:
        self.fire("on_stuck", node, node_id=node.id)
        error = StuckError(
            f"node {node.id!r} is ready but no edge matched and it has no 'otherwise'",
            node=node.id)
        if isinstance(self.graph.error_policy, SkipEdge):
            self.trace.errors.append(f"stuck: {error}")
            self.stuck = True
            return False
        self.fail(error, "stuck")
        return False  # pragma: no cover - fail() always raises

    def _note_stop(self, node: Node) -> None:
        if node.kind not in (NodeKind.ASK, NodeKind.SAY):
            return
        if not self.passed or self.passed[-1] != node.id:
            self.passed.append(node.id)

    def _return(self, node: Node) -> bool:
        runtime = self.runtime
        if not runtime.return_stack:
            self.fail(StuckError(f"return node {node.id!r} was reached with nothing to return to",
                                 node=node.id), "return")
            return False  # pragma: no cover
        frame = runtime.return_stack.pop()
        self._move(frame.node, returning=frame, via="return")
        return True

    # == moving between nodes =================================================

    def _move(
        self,
        to_id: str,
        *,
        edge: Edge | None = None,
        frame: Frame | None = None,
        returning: Frame | None = None,
        via: str = "edge",
    ) -> None:
        """Move to ``to_id``. ``via`` says why, and is passed to the exit and transition hooks:
        ``edge``, ``otherwise``, ``interceptor``, ``return``, ``rewind``, ``retries_exhausted``,
        ``error`` or ``start``."""
        graph = self.graph
        runtime = self.runtime
        source = self.node()
        target = graph.nodes[to_id]
        self.hops += 1
        if self.hops > graph.max_hops:
            self.fail(HopLimitError(
                f"more than {graph.max_hops} automatic moves in one step; the flow loops without "
                "waiting", node=to_id), "max_hops")
        if source is not None and frame is None:  # a digression is not a real departure
            self.fire("on_exit", source, node_id=source.id, via=via)
        self.fire("on_transition", target, from_node=source.id if source else None,
                  to_node=target.id, edge=edge, via=via)
        if edge is not None and edge.end_reason:
            self._set_end_reason(edge.end_reason)
        if frame is not None:
            runtime.return_stack.append(frame)
        runtime.previous_node = source.id if source else None
        runtime.current_node = target.id
        runtime.path.append((target.id, self.step_no))
        if len(runtime.path) > graph.max_path_length:
            del runtime.path[: len(runtime.path) - graph.max_path_length]
        runtime.node_entered_at = self.now
        self.moved = True
        self.trace.transitions.append(f"{source.id if source else '∅'}→{target.id}")
        if returning is not None:
            runtime.attempts = returning.attempts
            runtime.awaiting_speech = returning.awaiting_speech
            self.fresh = False
            self.resume_render = True
            self.fire("on_return", target, node_id=target.id)
            return
        revisited = runtime.visits.get(target.id, 0) > 0
        runtime.visits[target.id] = runtime.visits.get(target.id, 0) + 1
        runtime.attempts = 0
        runtime.awaiting_speech = False
        self.fresh = True
        if revisited and via != "rewind":
            for name in target.slots:
                if name in graph.slots and not graph.slots[name].sticky:
                    self._clear_slots((name,))
            if target.on_revisit:
                self._clear_slots(target.on_revisit.clear_slots)
        self.fire("on_enter", target, node_id=target.id)
        for signal in target.signals:
            payload: dict[str, Any] = dict(signal.data)
            for name in signal.slots:
                if name in self.session.slots:  # named explicitly, so sensitive ones are allowed
                    payload[name] = self.session.slots[name]
            self.emits.append(Emit(signal.name, payload))
        if target.kind is NodeKind.SAY:
            self.passed.append(target.id)
            runtime.awaiting_speech = target.wait_for_speech
        elif target.kind is NodeKind.TERMINAL:
            self._end(target.end_reason or "completed")

    # == ending ===============================================================

    def _abort(self, reason: str) -> None:
        self.aborted = True
        self._end(reason)

    def _set_end_reason(self, reason: str) -> None:
        """Record why the session ends. The first reason wins; the outcome is known at once."""
        runtime = self.runtime
        if runtime.end_reason is not None:
            return
        runtime.end_reason = reason
        runtime.end_reason_pos = len(runtime.path) - 1
        outcomes = self.graph.outcomes
        runtime.outcome = outcomes.resolve(reason) if outcomes else None

    def _end(self, fallback_reason: str) -> None:
        runtime = self.runtime
        self._set_end_reason(fallback_reason)
        if runtime.outcome is None and self.graph.outcomes:  # saved before the reason was resolved
            runtime.outcome = self.graph.outcomes.resolve(runtime.end_reason)
        runtime.phase = Phase.ENDED
        runtime.awaiting_speech = False
        node = self.node()
        self.fire("on_terminal", node, outcome=runtime.outcome, reason=runtime.end_reason)
        self.fire("on_session_end", node)

    # == rendering ============================================================

    def resolve(self, node: Node, *, retry: bool, resume: bool) -> ResolvedNode:
        graph = self.graph
        content = graph.content_for(node)
        speech = protocol = tool_rule = None
        if content is not None:
            chosen = content.speech
            if retry and content.retry_speech:
                chosen = content.retry_speech
            if resume and content.resume_speech:
                chosen = content.resume_speech
            speech = self._fill(chosen)
            protocol = self._fill(content.protocol)
            tool_rule = self._fill(content.tool_rule)
        specs: list[SlotSpec] = []
        if node.kind is NodeKind.ASK:
            for required, names in ((True, node.slots), (False, node.optional_slots)):
                for name in names:
                    slot = graph.slots[name]
                    specs.append(SlotSpec(name, slot.type.value, slot.describe(), slot.choices,
                                          required, name in self.session.slots, slot.sensitive))
        directives = []
        for directive in graph.directives:
            if directive.when is None or bool(evaluate(directive.when.expr, self.env)):
                directives.append(self._fill(directive.text) or "")
        return ResolvedNode(node.id, node.kind, speech, protocol, tool_rule, tuple(specs),
                            tuple(directives), retry, resume)

    def _fill(self, text: str | None) -> str | None:
        if text is None:
            return None
        resolvers = self.engine.resolvers
        view = self.view()

        def lookup(key: str) -> str:
            if resolvers is None:
                raise PlaceholderError(f"no resolver for placeholder {{{key}}}")
            return resolvers.resolve(key, view)

        return fill(text, lookup)

    def _render_ids(self) -> list[str]:
        ids = list(self.passed)
        node = self.node()
        if node is not None and node.kind in (NodeKind.ASK, NodeKind.SAY) \
                and not self.session.ended and (not ids or ids[-1] != node.id):
            ids.append(node.id)
        return ids

    def _render(self, ids: list[str]) -> PromptPayload | None:
        if not ids:
            return None
        current = self.runtime.current_node
        nodes = [
            self.resolve(self.graph.nodes[i], retry=self.retry_due and i == current,
                         resume=self.resume_render and i == current)
            for i in ids
        ]
        if self.resumed and nodes:
            known = {
                name: value for name, value in self.session.slots.items()
                if not self.graph.is_sensitive(name)
            }
            return self.engine.renderer.render_resume(nodes[-1], known, self.view(), self.graph)
        return self.engine.renderer.render(nodes, self.view(), self.graph)

    def render_current(self) -> PromptPayload | None:
        """The current node's prompt (used for duplicates, where nothing was run)."""
        node = self.node()
        if node is None or node.kind not in (NodeKind.ASK, NodeKind.SAY) or self.session.ended:
            return None
        return self._render([node.id])

    # == step results ==================================================

    def _status(self) -> StepStatus:
        if self.session.ended:
            return StepStatus.TERMINAL
        if self.moved:
            return StepStatus.ADVANCED
        if self.stuck:
            return StepStatus.STUCK
        if any(kind == "rejected" for kind, _, _ in self.items):
            return StepStatus.REJECTED
        return StepStatus.WAITING

    def _tool_response(self, status: StepStatus) -> str:
        parts: list[str] = []
        for kind, name, detail in self.items:
            if kind == "accepted":
                parts.append(f"accepted: {name}={self.shown(name, detail)}")
            elif kind == "rejected":
                parts.append(f"rejected: {detail}; ask again")
            else:
                parts.append(f"ignored: {name} was already recorded")
        parts.extend(self.notes)
        runtime = self.runtime
        if status is StepStatus.TERMINAL:
            parts.append(f"session ended ({runtime.end_reason})")
        elif self.moved:
            parts.append(f"now at {runtime.current_node}")
        elif status is StepStatus.STUCK:
            parts.append(f"stuck at {runtime.current_node}: no edge matched")
        elif not parts:
            parts.append(f"nothing changed; still at {runtime.current_node}")
        return "; ".join(parts)

    def finalize(self) -> StepResult:
        runtime = self.runtime
        prompt: PromptPayload | None = None
        if not self.aborted:
            try:
                prompt = self._render(self._render_ids())
            except OrpheusError as exc:
                prompt = self._rerender_after(exc)
        inject = (self.moved or self.retry_due or self.stay or self.resumed) \
            and prompt is not None
        status = self._status()
        tool_response = self._tool_response(status)
        actions: list[Action] = list(self.emits)
        if inject and prompt is not None:
            actions.append(Speak(prompt))
        if self.moved or self.session.ended:
            actions.append(Persist())
        if self.session.ended:
            actions.append(End(runtime.outcome, runtime.end_reason))
        # 16 commit
        runtime.step_seq = self.step_no
        runtime.updated_at = self.now
        if self.event is not None and self.event.event_id:
            runtime.recent_events.append(
                {"id": self.event.event_id, "status": status.value, "tool_response": tool_response})
            del runtime.recent_events[: max(0, len(runtime.recent_events) - RECENT_EVENTS)]
        # 18 trace
        self.trace.actions = list(actions)
        self.trace.status = status.value
        return StepResult(
            session=self.session, status=status, node=runtime.current_node, prompt=prompt,
            inject=inject, tool_response=tool_response, actions=tuple(actions),
            outcome=runtime.outcome, end_reason=runtime.end_reason, step_seq=self.step_no,
            trace=self.trace,
        )

    def _rerender_after(self, exc: OrpheusError) -> PromptPayload | None:
        """A failure while rendering goes through the error policy, then renders once more."""
        try:
            self.fail(exc, "render")
        except _Reroute as reroute:
            self._reroute(reroute.node)
            return self._render(self._render_ids())
        return None  # pragma: no cover - fail() always raises
