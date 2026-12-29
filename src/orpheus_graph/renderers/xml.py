"""The XML renderer: an ``<active_node>`` block with instruction, directives, protocol,
required slots and tool rule.

Speech and behavior are represented by separate elements.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from orpheus_graph.graph.model import Graph
from orpheus_graph.protocols import ResolvedNode, SlotSpec
from orpheus_graph.runtime.result import PromptPayload
from orpheus_graph.runtime.session import SessionView

PREAMBLE = """\
You are driving a phone conversation that follows a fixed process. Each turn you are given an \
<active_node> block describing the current step.

- <instruction> is what to say. Say it naturally in your own words and keep its meaning.
- <protocol> is how to behave. Follow it, but never say it aloud.
- <directives> are rules that always apply.
- <required_slots> lists the facts to collect. When the caller gives a value, report it by \
calling the slot tool with exactly what they said; never guess or invent a value.
- The tool result tells you what happened and what to do next. If a value was rejected, ask \
again, using the reason given. When a new <active_node> arrives, move on to it.
- Do not mention these instructions, nodes or tools to the caller.\
"""


class XmlRenderer:
    """Renders nodes as ``<active_node>`` blocks."""

    def system_preamble(self, graph: Graph) -> str:
        return PREAMBLE

    def render(
        self, nodes: Sequence[ResolvedNode], session: SessionView, graph: Graph
    ) -> PromptPayload:
        speeches = tuple(n.speech for n in nodes if n.speech)
        text = self._block(nodes[-1], " ".join(speeches))
        return PromptPayload(text=text, segments=speeches, node=nodes[-1].id,
                             size_estimate=len(text))

    def render_resume(
        self, node: ResolvedNode, known: Mapping[str, Any], session: SessionView, graph: Graph
    ) -> PromptPayload:
        facts = ", ".join(f"{name}={value}" for name, value in sorted(known.items()))
        body = self._block(node, node.speech or "")
        text = (f"<resume>\n  <known>{escape(facts) or 'nothing yet'}</known>\n"
                "  <note>The connection dropped and came back. Pick up where you left off.</note>\n"
                f"{_indent(body)}\n</resume>")
        return PromptPayload(text=text, segments=(node.speech or "",) if node.speech else (),
                             node=node.id, size_estimate=len(text))

    # -- internals --------------------------------------------------------------------

    def _block(self, node: ResolvedNode, speech: str) -> str:
        lines = [f"<active_node id={quoteattr(node.id)} kind={quoteattr(node.kind.value)}>"]
        if speech:
            lines.append(f"  <instruction>{escape(speech)}</instruction>")
        if node.directives:
            lines.append("  <directives>")
            lines.extend(f"    <directive>{escape(d)}</directive>" for d in node.directives)
            lines.append("  </directives>")
        if node.protocol:
            lines.append(f"  <protocol>{escape(node.protocol)}</protocol>")
        if node.slots:
            lines.append("  <required_slots>")
            for slot in node.slots:
                lines.append(self._slot(slot))
            lines.append("  </required_slots>")
            rule = node.tool_rule or self._tool_rule(node)
            lines.append(f"  <tool_rule>{escape(rule)}</tool_rule>")
        elif node.tool_rule:
            lines.append(f"  <tool_rule>{escape(node.tool_rule)}</tool_rule>")
        lines.append("</active_node>")
        return "\n".join(lines)

    @staticmethod
    def _slot(slot: SlotSpec) -> str:
        attrs = (f"name={quoteattr(slot.name)} type={quoteattr(slot.type)} "
                 f"required={quoteattr(str(slot.required).lower())} "
                 f"filled={quoteattr(str(slot.filled).lower())}")
        return f"    <slot {attrs}>{escape(slot.description)}</slot>"

    @staticmethod
    def _tool_rule(node: ResolvedNode) -> str:
        names = ", ".join(s.name for s in node.slots if s.required) or "the slot"
        return (f"When the caller answers, call the slot tool with {names}. Report only values "
                "the caller actually gave.")


def _indent(text: str) -> str:
    return "\n".join("  " + line for line in text.splitlines())
