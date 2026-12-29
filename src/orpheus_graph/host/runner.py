"""The runner: load, step, save, act. Optional; the engine works without it.

Everything impure lives here: the store, the clock, the handlers, telemetry and the
per-session lock. About a hundred lines on purpose.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable, Mapping
from typing import Any

from orpheus_graph.errors import ActionDeliveryError, ReservedFeatureError, SessionError
from orpheus_graph.host.catalog import GraphCatalog
from orpheus_graph.host.clock import SystemClock
from orpheus_graph.host.eventlog import EventLog
from orpheus_graph.protocols import ActionHandler, Clock, SessionStore, Telemetry
from orpheus_graph.runtime.engine import Engine
from orpheus_graph.runtime.events import Event
from orpheus_graph.runtime.result import StepResult
from orpheus_graph.stores.memory import MemoryStore
from orpheus_graph.types import MigrationPolicy

log = logging.getLogger("orpheus_graph")


class Runner:
    """Drives sessions through the engine, with storage, ordering and telemetry.

    ``engine_options`` are the keyword arguments of :class:`Engine` (``renderer``,
    ``resolvers``, ``services``). For each ``dispatch`` it takes that session's lock, loads the
    session, finds the graph version it is pinned to, steps, saves with ``expected_seq``, tells
    telemetry, then passes each action to the handlers in order. If the step raises, nothing is
    saved. Handlers run after the save, so a failing handler cannot undo a decided step: the
    failure is logged and re-raised.
    """

    def __init__(
        self,
        catalog: GraphCatalog,
        engine_options: Mapping[str, Any],
        store: SessionStore | None = None,
        handlers: Iterable[ActionHandler] = (),
        telemetry: Iterable[Telemetry] = (),
        clock: Clock | None = None,
        migration: MigrationPolicy = MigrationPolicy.PIN,
        event_log: EventLog | None = None,
    ) -> None:
        if migration is MigrationPolicy.MIGRATE:
            raise ReservedFeatureError("MigrationPolicy.MIGRATE is reserved and not built in 0.1")
        self.catalog = catalog
        self.engine_options = dict(engine_options)
        self.store: SessionStore = store if store is not None else MemoryStore()
        self.handlers = list(handlers)
        self.telemetry = list(telemetry)
        self.clock: Clock = clock if clock is not None else SystemClock()
        self.migration = migration
        self.event_log = event_log
        self._engines: dict[tuple[str, str], Engine] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # -- public API -----------------------------------------------------------------------

    def start(
        self,
        graph_name: str,
        session_id: str,
        context: Mapping[str, Any] | None = None,
        slots: Mapping[str, Any] | None = None,
        version: str | None = None,
    ) -> StepResult:
        graph = self.catalog.get(graph_name, version)
        with self._lock(session_id):
            if self.store.load(session_id) is not None:
                raise SessionError(f"session {session_id!r} already exists")
            engine = self._engine(graph.key)
            now = self.clock.now()
            began = time.perf_counter()
            result = engine.start(session_id, context=context, slots=slots, now=now)
            elapsed_us = (time.perf_counter() - began) * 1e6
            self.store.save(result.session, expected_seq=0)
            if self.event_log is not None:
                self.event_log.record_start(result, graph=graph.key, context=context or {},
                                            slots=slots or {}, now=now)
            self._after(result, elapsed_us)
            return result

    def dispatch(self, session_id: str, event: Event) -> StepResult:
        with self._lock(session_id):
            session = self.store.load(session_id)
            if session is None:
                raise SessionError(f"no session {session_id!r} in the store")
            engine = self._engine(self._graph_key(session.graph_name, session.graph_version))
            now = self.clock.now()
            began = time.perf_counter()
            result = engine.step(session, event, now=now)
            elapsed_us = (time.perf_counter() - began) * 1e6
            if not result.duplicate:
                self.store.save(result.session, expected_seq=session.runtime.step_seq)
                if self.event_log is not None:
                    self.event_log.record_step(event, now, result)
            self._after(result, elapsed_us)
            return result

    # -- internals ------------------------------------------------------------------------

    def _graph_key(self, name: str, version: str) -> tuple[str, str]:
        if self.migration is MigrationPolicy.REJECT:
            newest = self.catalog.latest(name)
            if newest.version != version:
                raise SessionError(
                    f"session is pinned to {name!r} {version!r}, but the newest version is "
                    f"{newest.version!r} and the migration policy is REJECT")
        return self.catalog.get(name, version).key

    def _engine(self, key: tuple[str, str]) -> Engine:
        with self._guard:
            engine = self._engines.get(key)
            if engine is None:
                engine = Engine(self.catalog.get(*key), clock=self.clock, **self.engine_options)
                self._engines[key] = engine
            return engine

    def _lock(self, session_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(session_id, threading.Lock())

    def _after(self, result: StepResult, elapsed_us: float) -> None:
        for telemetry in self.telemetry:
            telemetry.on_trace(result.trace, elapsed_us)
        # Every action is offered to every handler even if one fails, so a failing Emit cannot
        # stop the End that follows it. The failures are reported together afterwards.
        failures: list[tuple[Any, Exception]] = []
        for action in result.actions:
            for handler in self.handlers:
                try:
                    handler.handle(action, result.session)
                except Exception as exc:
                    log.exception("handler %r failed on %s", handler, type(action).__name__)
                    failures.append((action, exc))
        if failures:
            raise ActionDeliveryError(
                f"{len(failures)} action(s) were not delivered: {failures[0][1]}", result,
                failures) from failures[0][1]
