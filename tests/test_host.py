import threading

import pytest

import orpheus_graph as orp
from orpheus_graph.runtime.events import event_from_dict, event_to_dict
from orpheus_graph.testing import FrozenClock
from tests.conftest import make_booking_builder


def make_runner(booking, **kwargs):
    resolvers = orp.ResolverRegistry().context("name").slot("date").slot("callback_time")
    options = {"renderer": orp.renderers.XmlRenderer(), "resolvers": resolvers}
    return orp.host.Runner(orp.host.GraphCatalog([booking]), options,
                           clock=kwargs.pop("clock", FrozenClock()), **kwargs)


class Recorder:
    def __init__(self):
        self.actions = []
        self.traces = []

    def handle(self, action, session):
        self.actions.append(type(action).__name__)

    def on_trace(self, trace, elapsed_us):
        self.traces.append((trace.step_seq, elapsed_us))


def test_runner_loads_steps_saves_and_acts(booking):
    recorder = Recorder()
    runner = make_runner(booking, handlers=[recorder], telemetry=[recorder])
    first = runner.start("booking", "call-1", context={"name": "Asha"})
    assert first.node == "greeting" and runner.store.load("call-1").runtime.step_seq == 1
    result = runner.dispatch("call-1", orp.SlotUpdate("is_right_person", True, event_id="t1"))
    assert result.node == "party_size" and runner.store.load("call-1").node == "party_size"
    assert recorder.actions[:2] == ["Speak", "Persist"] and [s for s, _ in recorder.traces] == [1, 2]
    assert all(us >= 0 for _, us in recorder.traces)
    twice = runner.dispatch("call-1", orp.SlotUpdate("is_right_person", True, event_id="t1"))
    assert twice.duplicate and runner.store.load("call-1").runtime.step_seq == 2


def test_runner_refuses_duplicate_sessions_and_unknown_ones(booking):
    runner = make_runner(booking)
    runner.start("booking", "c", context={"name": "A"})
    with pytest.raises(orp.SessionError, match="already exists"):
        runner.start("booking", "c", context={"name": "A"})
    with pytest.raises(orp.SessionError, match="no session"):
        runner.dispatch("nobody", orp.UserTurn())
    with pytest.raises(orp.SessionError, match="no graph named 'missing'"):
        runner.start("missing", "x")


def test_a_failing_step_saves_nothing(booking_builder):
    booking_builder.functions.hook("boom")(lambda ctx: 1 / 0)
    booking_builder.hooks(on_slot_filled="boom")
    runner = make_runner(booking_builder.freeze())
    runner.start("booking", "c", context={"name": "A"})
    with pytest.raises(orp.HookError):
        runner.dispatch("c", orp.SlotUpdate("is_right_person", True))
    assert runner.store.load("c").runtime.step_seq == 1


def test_a_failing_handler_does_not_undo_the_saved_step(booking):
    class Broken:
        def handle(self, action, session):
            raise RuntimeError("telephony is down")

    runner = make_runner(booking, handlers=[Broken()])
    with pytest.raises(orp.ActionDeliveryError) as caught:
        runner.start("booking", "c", context={"name": "A"})
    assert runner.store.load("c") is not None      # the decided step stands
    assert caught.value.result.session.id == "c"
    assert caught.value.failures and isinstance(caught.value.failures[0][1], RuntimeError)


def test_pin_and_reject_policies_with_two_versions():
    old = make_booking_builder().freeze()
    new_builder = make_booking_builder()
    new_builder.version = "1.1.0"
    new = new_builder.freeze()
    catalog = orp.host.GraphCatalog([old, new])
    resolvers = orp.ResolverRegistry().context("name").slot("date").slot("callback_time")
    options = {"renderer": orp.renderers.XmlRenderer(), "resolvers": resolvers}
    pin = orp.host.Runner(catalog, options, clock=FrozenClock())
    started = pin.start("booking", "c", context={"name": "A"}, version="1.0.0")
    assert started.session.graph_version == "1.0.0"
    assert pin.dispatch("c", orp.UserTurn()).session.graph_version == "1.0.0"   # stays pinned
    assert pin.start("booking", "d", context={"name": "A"}).session.graph_version == "1.1.0"

    reject = orp.host.Runner(catalog, options, store=pin.store, clock=FrozenClock(),
                             migration=orp.MigrationPolicy.REJECT)
    with pytest.raises(orp.SessionError, match="REJECT"):
        reject.dispatch("c", orp.UserTurn())
    assert reject.dispatch("d", orp.UserTurn()).node == "greeting"
    with pytest.raises(orp.ReservedFeatureError):
        orp.host.Runner(catalog, options, migration=orp.MigrationPolicy.MIGRATE)


def test_catalog_orders_versions_numerically():
    graphs = []
    for version in ("1.2.0", "1.10.0", "1.9.0"):
        builder = make_booking_builder()
        builder.version = version
        graphs.append(builder.freeze())
    catalog = orp.host.GraphCatalog(graphs)
    assert catalog.versions("booking") == ["1.2.0", "1.9.0", "1.10.0"]
    assert catalog.latest("booking").version == "1.10.0" and len(catalog) == 3
    with pytest.raises(orp.SessionError, match="1.2.0, 1.9.0, 1.10.0"):
        catalog.get("booking", "9.9.9")


def test_concurrent_dispatches_are_serialised(booking):
    runner = make_runner(booking)
    runner.start("booking", "c", context={"name": "A"})
    errors = []

    def poke(n):
        try:
            runner.dispatch("c", orp.UserTurn(event_id=f"e{n}"))
        except Exception as exc:       # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=poke, args=(n,)) for n in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and runner.store.load("c").runtime.step_seq == 21


def test_memory_store_is_an_independent_copy_with_optimistic_concurrency(engine):
    store = orp.stores.MemoryStore()
    session = engine.start("s", context={"name": "A"}, now=1.0).session
    store.save(session, expected_seq=0)
    loaded = store.load("s")
    assert loaded == session and loaded is not session
    loaded.slots["x"] = 1
    assert "x" not in store.load("s").slots
    with pytest.raises(orp.ConcurrencyError, match="step 1"):
        store.save(session, expected_seq=0)
    store.save(session, expected_seq=1)
    store.delete("s")
    assert store.load("s") is None and len(store) == 0


def test_memory_store_retention_drops_old_sessions(engine):
    clock = FrozenClock(100.0)
    store = orp.stores.MemoryStore(retention_s=60, clock=clock)
    store.save(engine.start("s", context={"name": "A"}, now=100.0).session)
    clock.advance(30)
    assert store.load("s") is not None
    clock.advance(40)
    assert store.load("s") is None
    store.save(engine.start("t", context={"name": "A"}, now=170.0).session)
    clock.advance(100)
    assert store.purge() == 1
    with pytest.raises(ValueError):
        orp.stores.MemoryStore(retention_s=5)


def test_event_dict_round_trip():
    events = [orp.SlotUpdate("n", 3, 0.9, orp.Source.HOST, event_id="a"),
              orp.SlotBatch.of({"a": 1, "b": "x"}, event_id="b"), orp.UserTurn("hi"),
              orp.SpeechCompleted("n"), orp.SpeechInterrupted("n"), orp.NoResponse(4.0),
              orp.TimerFired("t"), orp.ExternalEvent("hook", {"k": 1}), orp.Resumed(),
              orp.Aborted("hung_up")]
    for event in events:
        assert event_from_dict(event_to_dict(event)) == event
    with pytest.raises(ValueError, match="unknown event type"):
        event_from_dict({"type": "Nope"})


def test_event_log_records_and_reads(booking, tmp_path):
    log = orp.host.EventLog(tmp_path / "c.jsonl")
    runner = make_runner(booking, event_log=log)
    runner.start("booking", "c", context={"name": "A"})
    runner.dispatch("c", orp.SlotUpdate("is_right_person", True, event_id="x"))
    runner.dispatch("c", orp.SlotUpdate("is_right_person", True, event_id="x"))   # duplicate
    entries = list(log.entries())
    assert [e["kind"] for e in entries] == ["start", "event"]
    assert entries[1]["result"]["transitions"][0] == "greeting→intro"
    with pytest.raises(orp.LoadError, match="does not exist"):
        list(orp.host.EventLog(tmp_path / "none.jsonl").entries())


def test_system_clock_moves_forward():
    clock = orp.host.SystemClock()
    assert clock.now() > 1_600_000_000


def test_resolver_registry(engine):
    resolvers = orp.ResolverRegistry()
    resolvers.context("name").slot("when", "date").function("note", lambda view: f"for {view.id}")
    resolvers.table("hours", {"north": {"open": "9", "close": "17"}}, key="branch")
    session = orp.Session("s1", "g", "1", context={"name": "Asha", "branch": "north"},
                          slots={"date": "2026-01-01"})
    view = session.view()
    assert resolvers.resolve("name", view) == "Asha"
    assert resolvers.resolve("when", view) == "2026-01-01"
    assert resolvers.resolve("note", view) == "for s1"
    assert resolvers.resolve("hours.close", view) == "17"
    assert resolvers.keys() == {"name", "when", "note", "hours"}
    for bad in ("hours", "hours.nope", "unknown"):
        with pytest.raises(orp.PlaceholderError):
            resolvers.resolve(bad, view)
    with pytest.raises(ValueError):
        resolvers.context("name")
    with pytest.raises(orp.PlaceholderError, match="empty"):
        orp.ResolverRegistry().slot("date").resolve("date", orp.Session("s", "g", "1").view())
    with pytest.raises(orp.PlaceholderError, match="did not supply"):
        orp.ResolverRegistry().context("name").resolve("name", orp.Session("s", "g", "1").view())


def test_a_failing_handler_does_not_stop_the_remaining_actions(booking):
    seen = []

    class FailsOnFirst:
        def handle(self, action, session):
            seen.append(type(action).__name__)
            if len(seen) == 1:
                raise RuntimeError("first action failed")

    runner = make_runner(booking, handlers=[FailsOnFirst()])
    with pytest.raises(orp.ActionDeliveryError, match="first action failed") as caught:
        runner.start("booking", "c", context={"name": "A"})
    assert len(seen) >= 2          # the actions after the failed one were still delivered
    assert len(caught.value.failures) == 1         # only the one that failed is reported
