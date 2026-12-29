# Voice simulation

This example connects two Gemini Live sessions. Orpheus drives the booking agent and a persona prompt drives the customer. The example saves transcripts under `runs/`.

## Run

The simulation requires Google Cloud credentials and incurs model usage charges.

```powershell
python -m pip install -e ".[live,yaml]"
gcloud auth application-default login
$env:GOOGLE_CLOUD_PROJECT = "<project-id>"
python -m examples.04_voice_simulation.run cooperative
```

Optional settings are `GOOGLE_CLOUD_LOCATION`, `LIVE_MODEL` and `MAX_CALL_SECONDS`. Personas are defined in `scenarios.json`.

The tests exercise the call orchestration with scripted sessions.
