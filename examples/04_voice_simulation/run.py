"""Two AI voices on one call: a booking agent (Orpheus + Gemini Live) and an AI customer.

    GOOGLE_CLOUD_PROJECT=my-project python -m examples.04_voice_simulation.run cooperative

Run it from the repository root. It needs ``pip install "orpheus-graph[live]"`` and
application-default credentials for Vertex AI. It makes real, billed model calls (a short call is
a few thousand tokens). Transcripts are written to ``runs/``.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from google import genai
from google.genai import types

import orpheus_graph as orp
from orpheus_graph.adapters.gemini_live import GeminiLiveAdapter
from orpheus_graph.host import GraphCatalog, Runner
from orpheus_graph.stores.memory import MemoryStore

from .audio import Transcript
from .call import VoiceCall
from .scenario import Scenario, load_scenarios

HERE = Path(__file__).resolve().parent
GRAPH_FILE = HERE.parent / "03_table_booking" / "graph.yaml"
AGENT_PERSONA = "You are a polite restaurant booking agent on a phone call. Speak briefly."
SESSION_ID = "sim-1"


@dataclass(frozen=True)
class Settings:
    project: str
    location: str = "us-central1"
    model: str = "gemini-3.8-live"
    max_seconds: float = 150.0               # a cost cap

    @classmethod
    def from_env(cls) -> Settings:
        project = os.environ.get("GOOGLE_CLOUD_PROJECT")
        if not project:
            sys.exit("set GOOGLE_CLOUD_PROJECT to a project with the Vertex AI API enabled")
        return cls(
            project=project,
            location=os.environ.get("GOOGLE_CLOUD_LOCATION", cls.location),
            model=os.environ.get("LIVE_MODEL", cls.model),
            max_seconds=float(os.environ.get("MAX_CALL_SECONDS", cls.max_seconds)),
        )


def live_config(system: str, tools: list[types.Tool] | None = None) -> types.LiveConnectConfig:
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=system,
        tools=tools,
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )


async def simulate(scenario: Scenario, settings: Settings) -> Transcript:
    graph = orp.load(GRAPH_FILE)
    runner = Runner(
        GraphCatalog([graph]),
        {"renderer": orp.renderers.XmlRenderer(), "resolvers": orp.ResolverRegistry.infer(graph)},
        store=MemoryStore(),
    )
    adapter = GeminiLiveAdapter(runner, graph.name)
    agent_config = adapter.config(graph, persona=AGENT_PERSONA)
    slot_tool = types.Tool(function_declarations=[
        types.FunctionDeclaration(**agent_config["tools"][0]["function_declarations"][0])])

    client = genai.Client(vertexai=True, project=settings.project, location=settings.location)
    live = client.aio.live
    async with (
        live.connect(model=settings.model,
                     config=live_config(agent_config["system_instruction"], [slot_tool])) as agent,
        live.connect(model=settings.model,
                     config=live_config(scenario.customer_prompt())) as customer,
    ):
        call = VoiceCall(runner, adapter, SESSION_ID, scenario, agent, customer,
                         settings.max_seconds)
        return await call.run()


def save(transcript: Transcript, scenario_name: str, out_dir: Path) -> str:
    """Write the transcript as JSON and Markdown; return the Markdown."""
    out_dir.mkdir(exist_ok=True)
    stem = f"{scenario_name}-{time.strftime('%Y%m%d-%H%M%S')}"
    markdown = transcript.markdown(f"Voice simulation: {scenario_name}")
    (out_dir / f"{stem}.json").write_text(json.dumps(transcript.lines, indent=2))
    (out_dir / f"{stem}.md").write_text(markdown)
    return markdown


def main() -> None:
    scenarios = load_scenarios(HERE / "scenarios.json")
    name = sys.argv[1] if len(sys.argv) > 1 else "cooperative"
    if name not in scenarios:
        sys.exit(f"unknown scenario {name!r}; choose from {', '.join(scenarios)}")
    transcript = asyncio.run(simulate(scenarios[name], Settings.from_env()))
    print(save(transcript, name, HERE / "runs"))


if __name__ == "__main__":
    main()
