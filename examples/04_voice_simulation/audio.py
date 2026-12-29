"""Small audio and transcript helpers (standard library only)."""

from __future__ import annotations

from array import array
from dataclasses import dataclass, field


def resample(pcm: bytes, from_hz: int, to_hz: int) -> bytes:
    """Linear-interpolation resampling of 16-bit mono PCM. Good enough for speech."""
    if from_hz == to_hz or not pcm:
        return pcm
    source = array("h")
    source.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    count = int(len(source) * to_hz / from_hz)
    out = array("h")
    step = from_hz / to_hz
    for i in range(count):
        position = i * step
        index = int(position)
        fraction = position - index
        nxt = source[min(index + 1, len(source) - 1)]
        out.append(int(source[index] * (1 - fraction) + nxt * fraction))
    return out.tobytes()


@dataclass
class Transcript:
    """Speech fragments in order, merged into one line per uninterrupted turn."""

    lines: list[dict[str, str]] = field(default_factory=list)

    def add(self, role: str, text: str) -> None:
        if not text.strip():
            return
        if self.lines and self.lines[-1]["role"] == role and self.lines[-1]["kind"] == "speech":
            self.lines[-1]["text"] += text
        else:
            self.lines.append({"role": role, "kind": "speech", "text": text})

    def note(self, role: str, text: str) -> None:
        """A non-speech line: a tool call, a node change, a prompt sent to a side."""
        self.lines.append({"role": role, "kind": "note", "text": text})

    def markdown(self, title: str) -> str:
        out = [f"# {title}", ""]
        for line in self.lines:
            text = line["text"].strip()
            if line["kind"] == "speech":
                out.append(f"**{line['role']}:** {text}")
            else:
                out.append(f"> _{line['role']}: {text}_")
            out.append("")
        return "\n".join(out)
