# Orpheus Graph

Orpheus Graph is a Python library for defining and executing conversation workflows. A flow declares slots, nodes and conditional edges. The engine applies events to a session and returns the next prompt, actions and a decision trace.

## Installation

```bash
pip install orpheus-graph
```

Python 3.11 or later is required. Install `orpheus-graph[yaml]` to load YAML files, or `orpheus-graph[live]` for the optional Gemini Live adapter.

## Quick start

```python
from orpheus_graph import Ask, Constant, Finish, Flow, Int, Say


class TableBooking(Flow):
    party_size = Int(min=1, max=40)
    max_party = Constant(8)

    ask_size = Ask("How many people is the booking for?", slot=party_size)
    large_group = Say("Our events team handles bookings for larger groups.", wait=True)
    confirmed = Say("Your booking is confirmed.", wait=True)
    end = Finish()

    ask_size.go(large_group, when=party_size > max_party, end_reason="too_large")
    ask_size.go(confirmed, when=party_size <= max_party, end_reason="completed")
    large_group >> end
    confirmed >> end


call = TableBooking.call("call-123")
result = call.fill(party_size=6)
print(call.node)
print(result.trace.why())
```

The flow is validated when the class is created. `call.fill` applies a slot update and returns a result containing the prompt, actions and trace. The host is responsible for carrying out actions and delivering subsequent events.

## Command line

```bash
orpheus --help
orpheus ui my_package.flows:TableBooking
orpheus validate examples/03_table_booking/graph.yaml
```

## API

Use `Flow` for class-based definitions or `GraphBuilder` to construct graphs programmatically. For explicit session management, use `Engine.start` and `Engine.step`. The `Dialogue` helper manages a session for a single caller.

The library does not provide speech recognition, speech synthesis or telephony. Integrate the engine with your application or voice framework.

## Development

```bash
python -m pip install -e ".[dev]"
pytest
ruff check src tests examples
mypy src
```

See [examples](examples/README.md) for runnable flows and [schemas](schemas/) for the serialized formats.

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
