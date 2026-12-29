# Examples

Run the commands from the repository root after installing the development dependencies.

| Directory | Contents |
|---|---|
| `01_minimal/` | A class-based flow with one question and two endings |
| `02_support_triage/` | A flow with retries and a handoff |
| `03_table_booking/` | Class-based and YAML definitions, simulation scenarios and a golden trace |
| `04_voice_simulation/` | A Gemini Live voice simulation |

Validate and simulate the table-booking graph.

```bash
orpheus validate examples/03_table_booking/graph.yaml
orpheus simulate examples/03_table_booking/graph.yaml --scenario examples/03_table_booking/scenarios.yaml --min-coverage 1
orpheus viz examples/03_table_booking/graph.yaml
```
