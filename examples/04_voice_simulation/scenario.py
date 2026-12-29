"""Scenarios: who the customer is, what they know, and an optional mid-call change of mind."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Twist:
    """A private note sent to the customer when the flow reaches ``when_node``."""

    when_node: str
    say: str


@dataclass(frozen=True)
class Scenario:
    name: str
    persona: str
    facts: dict[str, Any]
    twist: Twist | None = None

    @property
    def customer_name(self) -> str:
        return str(self.facts["name"])

    def customer_prompt(self) -> str:
        known = "; ".join(f"{key.replace('_', ' ')}: {value}" for key, value in self.facts.items())
        return (
            f"{self.persona} A restaurant is phoning you to confirm a table booking. "
            f"Facts you know: {known}. Answer only what you are asked, in one short sentence, "
            "in a natural spoken voice. Never say you are an AI. "
            "Do not speak until you are spoken to."
        )


def load_scenarios(path: Path) -> dict[str, Scenario]:
    """Read ``scenarios.json`` into scenarios, keyed by name."""
    scenarios = {}
    for raw in json.loads(path.read_text()):
        twist = Twist(**raw["twist"]) if raw.get("twist") else None
        scenarios[raw["name"]] = Scenario(raw["name"], raw["customer"], raw["facts"], twist)
    return scenarios
