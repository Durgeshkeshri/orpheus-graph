"""The graph validator.

``freeze()`` depends on it, so it lives with the model. It collects every problem it
can find in one pass, so an author can fix them together.
"""

from __future__ import annotations

from typing import Any

from orpheus_graph.graph.condition import references, structural_problems
from orpheus_graph.graph.content import fragment_refs, placeholders
from orpheus_graph.graph.model import Graph
from orpheus_graph.graph.node import Node
from orpheus_graph.graph.slot import ID_NAME, SLOT_NAME
from orpheus_graph.types import (
    RESERVED_KINDS,
    STAY,
    Correction,
    Fail,
    Goto,
    NodeKind,
    Prefilled,
    Proceed,
    Return,
)
from orpheus_graph.validation.report import Report

_RUNTIME_FACTS = {"attempts", "node_elapsed_s", "previous_node"}


def validate_graph(graph: Graph, resolvers: Any = None) -> Report:
    report = Report()
    _structure(graph, report)
    _slots(graph, report)
    _conditions(graph, report)
    _flow(graph, report)
    _content(graph, report, resolvers)
    _outcomes(graph, report)
    return report


# ---- helpers --------------------------------------------------------------------------


def _targets(graph: Graph, node: Node) -> list[str]:
    found = [edge.to for edge in node.edges]
    if node.otherwise:
        found.append(node.otherwise)
    if isinstance(node.retries_exhausted, Goto):
        found.append(node.retries_exhausted.node)
    if node.no_response and node.no_response.then:
        found.append(node.no_response.then.node)
    return found


def _successors(graph: Graph, node: Node) -> list[str]:
    return [t for t in _targets(graph, node) if t in graph.nodes]


def _reachable(graph: Graph) -> set[str]:
    if graph.entry not in graph.nodes:
        return set()
    seen = {graph.entry}
    stack = [graph.entry]
    extra = [i.to for i in graph.interceptors if isinstance(i.to, str) and i.to in graph.nodes]
    if isinstance(graph.error_policy, Goto) and graph.error_policy.node in graph.nodes:
        extra.append(graph.error_policy.node)
    seen.update(extra)
    stack.extend(extra)
    while stack:
        for nxt in _successors(graph, graph.nodes[stack.pop()]):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


# ---- structure ------------------------------------------------------------------------


def _structure(graph: Graph, report: Report) -> None:
    if graph.entry not in graph.nodes:
        report.error("entry-missing", "graph", f"entry node {graph.entry!r} does not exist")
    for node in graph.nodes.values():
        loc = f"node {node.id}"
        if not ID_NAME.match(node.id):
            report.error("bad-id", loc, "node ids are lower-case snake_case, e.g. pick_date")
        if node.kind in RESERVED_KINDS:
            report.error("reserved-kind", loc, f"node kind {node.kind.value!r} is reserved and "
                         "not built in 0.1")
        for edge in node.edges:
            if edge.to not in graph.nodes:
                report.error("edge-target-missing", f"{loc} -> {edge.to}",
                             f"edge points to node {edge.to!r}, which does not exist")
        if node.otherwise and node.otherwise not in graph.nodes:
            report.error("target-missing", loc, f"otherwise {node.otherwise!r} does not exist")
        policy = node.retries_exhausted
        if isinstance(policy, Goto) and policy.node not in graph.nodes:
            report.error("target-missing", loc, f"retries_exhausted target {policy.node!r} "
                         "does not exist")
        if isinstance(policy, Proceed) and not node.otherwise:
            report.error("proceed-without-otherwise", loc,
                         "retries_exhausted=Proceed() needs an 'otherwise' target")
        if node.no_response and node.no_response.then and \
                node.no_response.then.node not in graph.nodes:
            report.error("target-missing", loc, "no_response target does not exist")
        _kind_rules(node, report)
        leaves_by_policy = node.kind is NodeKind.ASK and isinstance(policy, Goto)
        if node.kind in (NodeKind.ASK, NodeKind.SAY, NodeKind.DECIDE) \
                and not node.edges and not node.otherwise and not leaves_by_policy:
            report.error("dead-end", loc, "a non-terminal node needs an edge or 'otherwise'")
    if isinstance(graph.error_policy, Goto) and graph.error_policy.node not in graph.nodes:
        report.error("target-missing", "graph", "error policy target "
                     f"{graph.error_policy.node!r} does not exist")
    reachable = _reachable(graph)
    for node_id in graph.nodes:
        if node_id not in reachable and graph.entry in graph.nodes:
            report.warning("unreachable", f"node {node_id}", "cannot be reached from the entry")
    if graph.entry in graph.nodes and \
            not any(graph.nodes[n].kind is NodeKind.TERMINAL for n in reachable):
        report.error("no-terminal", "graph", "no terminal node can be reached")
    if graph.max_hops < 1:
        report.error("bad-limit", "graph", "max_hops must be at least 1")


def _kind_rules(node: Node, report: Report) -> None:
    loc = f"node {node.id}"
    kind = node.kind
    if kind is not NodeKind.SAY and node.wait_for_speech:
        report.error("field-not-applicable", loc, "wait_for_speech only applies to say nodes")
    if kind is not NodeKind.ASK:
        for name, used in (
            ("slots", bool(node.slots)),
            ("optional_slots", bool(node.optional_slots)),
            ("max_retries", node.max_retries is not None),
            ("when_prefilled", node.when_prefilled is not Prefilled.SKIP),
            ("retries_exhausted", not isinstance(node.retries_exhausted, Fail)),
            ("a direct_only edge", any(e.direct_only for e in node.edges)),
        ):
            if used:
                report.error("field-not-applicable", loc, f"{name} only applies to ask nodes")
    if kind is NodeKind.ASK and not node.slots:
        report.error("ask-without-slots", loc, "an ask node must list the slots it collects")
    if kind in (NodeKind.TERMINAL, NodeKind.RETURN) and (node.edges or node.otherwise):
        report.error("field-not-applicable", loc,
                     f"a {kind.value} node has no edges and no 'otherwise'")
    if kind is not NodeKind.TERMINAL and node.end_reason:
        report.error("field-not-applicable", loc, "end_reason on a node only applies to terminal "
                     "nodes; put it on the edge that makes the decision")
    if kind in (NodeKind.DECIDE, NodeKind.RETURN, NodeKind.TERMINAL) and node.content:
        report.error("field-not-applicable", loc, f"a {kind.value} node says nothing, so it has "
                     "no content")
    if node.max_retries is not None and node.max_retries < 0:
        report.error("bad-limit", loc, "max_retries cannot be negative")
    if node.no_response or node.must_complete_speech:
        # Reserved: accepted in the schema, behaviour comes later.
        report.warning("reserved-behaviour", loc, "no_response and must_complete_speech are "
                       "accepted but not acted on in 0.1")


# ---- slots ----------------------------------------------------------------------------


def _slots(graph: Graph, report: Report) -> None:
    functions = graph.functions
    read: set[str] = set()
    for item in graph.interceptors:
        read |= references(item.when.expr).slots
    for node in graph.nodes.values():
        for edge in node.edges:
            read |= references(edge.when.expr).slots
    used_in_text: set[str] = set()
    for content in graph.contents.values():
        for text in content.texts():
            used_in_text |= placeholders(text)
    for directive in graph.directives:
        used_in_text |= placeholders(directive.text)

    for name, slot in graph.slots.items():
        loc = f"slot {name}"
        if not SLOT_NAME.match(name):
            report.error("bad-name", loc, "slot names are lower-case snake_case, e.g. party_size")
        if slot.is_derived:
            report.error("reserved-feature", loc, "derived slots are reserved and not built in "
                         "0.1; use an on_slot_filled hook")
        if slot.type.value == "enum" and not slot.choices:
            report.error("enum-without-choices", loc, "an enum slot needs 'choices'")
        if slot.min is not None and slot.max is not None and slot.min > slot.max:
            report.error("bad-range", loc, "min is greater than max")
        if slot.on_correction is Correction.REWIND and not any(
            slot.name in node.slots for node in graph.nodes.values()
        ):
            report.warning("rewind-without-owner", loc,
                           "on_correction='rewind' needs an ask node that lists the slot")
        if not functions.has("normalizer", slot.normalizer_name):
            report.error("function-missing", loc,
                         f"no normalizer named {slot.normalizer_name!r} is registered")
        for validator in slot.validators:
            if not functions.has("validator", validator):
                report.error("function-missing", loc,
                             f"no validator named {validator!r} is registered")
        if slot.min_confidence is not None and not 0 <= slot.min_confidence <= 1:
            report.error("bad-range", loc, "min_confidence must be between 0 and 1")
        if slot.default is not None and slot.sticky is False:
            report.info("odd-default", loc,
                        "a default on a non-sticky slot is rewritten on revisit")
        collected = any(name in n.accepts() for n in graph.nodes.values())
        if not collected and name not in read and name not in used_in_text:
            report.warning("slot-unused", loc, "declared but never collected, read or used")

    for node in graph.nodes.values():
        for slot_name in node.accepts():
            if slot_name not in graph.slots:
                report.error("slot-missing", f"node {node.id}",
                             f"slot {slot_name!r} is not declared")
        if node.on_revisit:
            for slot_name in node.on_revisit.clear_slots:
                if slot_name not in graph.slots:
                    report.error("slot-missing", f"node {node.id}",
                                 f"on_revisit clears undeclared slot {slot_name!r}")
        for signal in node.signals:
            for slot_name in signal.slots:
                if slot_name not in graph.slots:
                    report.error("slot-missing", f"node {node.id}",
                                 f"signal {signal.name!r} carries undeclared slot {slot_name!r}")

    for key in graph.sensitive_context:
        if not SLOT_NAME.match(key):
            report.warning("bad-name", "graph", f"sensitive_context key {key!r} is odd")


# ---- conditions -----------------------------------------------------------------------


def _check_expression(graph: Graph, report: Report, loc: str, expr: Any) -> None:
    for problem in structural_problems(expr):
        report.error("bad-condition", loc, problem)
    refs = references(expr)
    for name in sorted(refs.slots):
        if name not in graph.slots:
            report.error("slot-missing", loc, f"condition reads undeclared slot {name!r}")
    for name in sorted(refs.constants):
        if name not in graph.constants:
            report.error("constant-missing", loc, f"condition reads undeclared constant {name!r}")
    for name in sorted(refs.context):
        report.info("context-key", loc, f"condition reads context key {name!r}; the host must "
                    "supply it")
    for name in sorted(refs.runtime):
        if name.split(".")[0] not in _RUNTIME_FACTS | {"visits"}:
            report.error("bad-condition", loc, f"unknown runtime fact {name!r}")
    for name in sorted(refs.functions):
        if not graph.functions.has("condition", name):
            report.error("function-missing", loc, f"no condition named {name!r} is registered")
        report.info("opaque-condition", loc, f"uses the opaque condition {name!r}")
    _type_check(graph, report, loc, expr)


def _type_check(graph: Graph, report: Report, loc: str, expr: Any) -> None:
    """Flag a slot compared with a value of the wrong type or outside its choices."""
    if isinstance(expr, list):
        for item in expr:
            _type_check(graph, report, loc, item)
        return
    if not isinstance(expr, dict) or "py" in expr:
        return
    for op, args in expr.items():
        if op in ("==", "!=", "===", "!==") and isinstance(args, list) and len(args) == 2:
            left, right = args
            if isinstance(left, dict) and set(left) == {"var"} and left["var"] in graph.slots \
                    and not isinstance(right, dict):
                slot = graph.slots[left["var"]]
                if slot.choices and isinstance(right, str) and right not in slot.choices:
                    report.error("bad-comparison", loc, f"{right!r} is not one of the choices of "
                                 f"slot {slot.name!r}: {', '.join(slot.choices)}")
                elif slot.type.value == "bool" and right is not None \
                        and not isinstance(right, bool):
                    report.error("bad-comparison", loc, f"slot {slot.name!r} is a bool; compare "
                                 f"it with true or false, not {right!r}")
                elif slot.type.value in ("int", "float") and (
                        isinstance(right, bool) or not isinstance(right, int | float)):
                    report.error("bad-comparison", loc, f"slot {slot.name!r} is a number; "
                                 f"{right!r} is not")
        _type_check(graph, report, loc, args)


def _conditions(graph: Graph, report: Report) -> None:
    for node in graph.nodes.values():
        for edge in node.edges:
            _check_expression(graph, report, f"edge {node.id} -> {edge.to}", edge.when.expr)
    for item in graph.interceptors:
        loc = f"interceptor {item.id}"
        _check_expression(graph, report, loc, item.when.expr)
        refs = references(item.when.expr)
        if refs.opaque and not _py_reads_declared(item.when.expr):
            report.error("opaque-without-reads", loc,
                         "an interceptor using C.py must declare reads=[...]")
        if not refs.slots and not item.scope.require_slots:
            report.warning("interceptor-never-fires", loc,
                           "reads no slot, so it can never fire (interceptors fire only when a "
                           "slot they read is written)")
        for slot_name in item.scope.require_slots:
            if slot_name not in graph.slots:
                report.error("slot-missing", loc, f"scope requires undeclared slot {slot_name!r}")
        _negation_warning(graph, report, loc, item.when.expr)


def _py_reads_declared(expr: Any) -> bool:
    if isinstance(expr, list):
        return all(_py_reads_declared(e) for e in expr)
    if isinstance(expr, dict):
        if "py" in expr:
            return bool(expr.get("reads"))
        return all(_py_reads_declared(v) for v in expr.values())
    return True


def _negation_warning(graph: Graph, report: Report, loc: str, expr: Any) -> None:
    """A negated comparison is true while the slot is empty; suggest guarding with filled()."""
    if isinstance(expr, dict) and "!" in expr:
        inner = expr["!"][0] if isinstance(expr["!"], list) else expr["!"]
        if isinstance(inner, dict) and next(iter(inner)) in ("==", "<", "<=", ">", ">=", "in"):
            report.warning("negation-on-empty", loc, "a negated comparison is true while the slot "
                           "is empty; add .filled() to guard it")
    if isinstance(expr, dict):
        for value in expr.values():
            if isinstance(value, list):
                for item in value:
                    _negation_warning(graph, report, loc, item)


# ---- flow -----------------------------------------------------------------------------


def _flow(graph: Graph, report: Report) -> None:
    for item in graph.interceptors:
        loc = f"interceptor {item.id}"
        if not ID_NAME.match(item.id):
            report.error("bad-id", loc, "interceptor ids are lower-case snake_case")
        if item.to is not STAY and item.to not in graph.nodes:
            report.error("target-missing", loc, f"target {item.to!r} does not exist")
        if item.to is STAY and item.return_to is Return.CALLER:
            report.error("bad-interceptor", loc, "STAY cannot return to a caller")
        if item.return_to is Return.CALLER and item.max_depth < 1:
            report.error("bad-limit", loc, "max_depth must be at least 1")
        if graph.nodes and all(not item.in_scope(n) for n in graph.nodes.values()):
            report.warning("interceptor-no-scope", loc, "its scope excludes every node")
        target = item.to
        if item.return_to is Return.CALLER and isinstance(target, str) \
                and target in graph.nodes and not _can_return(graph, target):
            report.warning("no-return", loc, "pushes a return frame but no return node is "
                           "reachable from its target")
    has_pusher = any(i.return_to is Return.CALLER for i in graph.interceptors)
    for node in graph.nodes.values():
        if node.kind is NodeKind.RETURN and not has_pusher:
            report.warning("return-without-push", f"node {node.id}",
                           "no interceptor pushes a return frame, so this node can never return")
    _cycles(graph, report)
    _ending_speech(graph, report)


def _can_return(graph: Graph, start: str) -> bool:
    seen, stack = {start}, [start]
    while stack:
        node = graph.nodes[stack.pop()]
        if node.kind is NodeKind.RETURN:
            return True
        for nxt in _successors(graph, node):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return False


def _non_waiting(node: Node) -> bool:
    if node.kind in (NodeKind.DECIDE, NodeKind.RETURN):
        return True
    if node.kind is NodeKind.SAY:
        return not node.wait_for_speech
    return False


def _cycles(graph: Graph, report: Report) -> None:
    """Find cycles that never wait (would hit max_hops) and cycles with no way out."""
    reachable = _reachable(graph)
    non_waiting = {nid for nid in reachable if _non_waiting(graph.nodes[nid])}
    color: dict[str, int] = {}
    reported: set[frozenset[str]] = set()

    def visit(nid: str, path: list[str]) -> None:
        color[nid] = 1
        path.append(nid)
        for nxt in _successors(graph, graph.nodes[nid]):
            if nxt not in non_waiting:
                continue
            if color.get(nxt, 0) == 1:
                cycle = path[path.index(nxt):]
                key = frozenset(cycle)
                if key not in reported:
                    reported.add(key)
                    report.error("busy-cycle", f"node {nxt}",
                                 "a cycle made only of nodes that do not wait would hit "
                                 f"max_hops: {' -> '.join([*cycle, nxt])}")
            elif color.get(nxt, 0) == 0:
                visit(nxt, path)
        path.pop()
        color[nid] = 2

    for nid in sorted(non_waiting):
        if color.get(nid, 0) == 0:
            visit(nid, [])

    # A strongly connected cluster with no edge leaving it and no terminal inside is a trap.
    terminals = {n for n in reachable if graph.nodes[n].kind is NodeKind.TERMINAL}
    can_end: set[str] = set(terminals)
    changed = True
    while changed:
        changed = False
        for nid in reachable - can_end:
            if any(s in can_end for s in _successors(graph, graph.nodes[nid])) or \
                    graph.nodes[nid].kind is NodeKind.RETURN:
                can_end.add(nid)
                changed = True
    for nid in sorted(reachable - can_end):
        report.error("no-exit", f"node {nid}", "no path from here reaches a terminal node")

    # Sticky slots on a looped-back ask node are skipped on the second pass.
    for nid in reachable:
        node = graph.nodes[nid]
        if node.kind is NodeKind.ASK and node.on_revisit is None \
                and node.when_prefilled is Prefilled.SKIP and _on_cycle(graph, nid) \
                and any(graph.slots[s].sticky for s in node.slots if s in graph.slots):
            report.warning("sticky-loop", f"node {nid}",
                           "is on a cycle, its slots are sticky and it has no on_revisit, so the "
                           "question is skipped on the second pass")


def _on_cycle(graph: Graph, nid: str) -> bool:
    seen: set[str] = set()
    stack = list(_successors(graph, graph.nodes[nid]))
    while stack:
        cur = stack.pop()
        if cur == nid:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(_successors(graph, graph.nodes[cur]))
    return False


def _ending_speech(graph: Graph, report: Report) -> None:
    for node in graph.nodes.values():
        if node.kind is not NodeKind.ASK:
            continue
        for edge in node.edges:
            target = graph.nodes.get(edge.to)
            if target is not None and target.kind is NodeKind.TERMINAL:
                report.info("speech-before-terminal", f"{node.id} -> {edge.to}",
                            "ends the session straight from an ask node; use a say node with "
                            "wait_for_speech if a goodbye must be heard")


# ---- content --------------------------------------------------------------------------


def _content(graph: Graph, report: Report, resolvers: Any) -> None:
    for node in graph.nodes.values():
        loc = f"node {node.id}"
        in_registry = node.id in graph.registry_content
        if node.kind in (NodeKind.ASK, NodeKind.SAY):
            if node.content is None and not in_registry:
                report.error("no-content", loc, "an ask or say node needs content (inline or "
                             "in the content registry)")
            elif node.content is not None and in_registry:
                report.error("content-twice", loc, "content is both inline and in the registry")
            else:
                content = node.content or graph.registry_content.get(node.id)
                if content is not None and not content.speech and node.kind is NodeKind.SAY:
                    report.error("no-content", loc, "a say node needs speech")
                if content is not None and not content.speech and node.kind is NodeKind.ASK \
                        and not content.protocol:
                    report.error("no-content", loc, "an ask node needs speech or a protocol")
    for node_id in graph.registry_content:
        if node_id not in graph.nodes:
            report.warning("content-orphan", f"content {node_id}",
                           "names a node that does not exist")

    texts: list[tuple[str, str]] = []
    for node_id, content in graph.registry_content.items():
        texts += [(f"content {node_id}", t) for t in content.texts()]
    for node in graph.nodes.values():
        if node.content:
            texts += [(f"node {node.id}", t) for t in node.content.texts()]
    texts += [(f"directive {d.name}", d.text) for d in graph.directives]
    texts += [(f"fragment {name}", t) for name, t in graph.fragments.items()]
    for loc, text in texts:
        for name in sorted(fragment_refs(text)):
            if name not in graph.fragments:
                report.error("fragment-missing", loc, f"fragment {{@{name}}} does not exist")
    for name, text in graph.fragments.items():
        from orpheus_graph.graph.content import expand_fragments

        try:
            expand_fragments(text, graph.fragments)
        except ValueError as exc:
            report.error("fragment-cycle", f"fragment {name}", str(exc))
        except KeyError:
            pass
    for directive in graph.directives:
        if directive.when is not None:
            _check_expression(graph, report, f"directive {directive.name}", directive.when.expr)

    if resolvers is not None:
        known = resolvers.keys() if hasattr(resolvers, "keys") else set(resolvers)
        for loc, text in texts:
            for name in sorted(placeholders(text)):
                if not _resolvable(name, known):
                    report.error("placeholder-unresolved", loc,
                                 f"placeholder {{{name}}} has no resolver")


def _resolvable(name: str, known: Any) -> bool:
    return name in known or name.split(".")[0] in known


# ---- outcomes -------------------------------------------------------------------------


def _outcomes(graph: Graph, report: Report) -> None:
    if graph.outcomes is None:
        return
    reasons: set[str] = set()
    for node in graph.nodes.values():
        reasons.update(e.end_reason for e in node.edges if e.end_reason)
        if node.end_reason:
            reasons.add(node.end_reason)
    reasons.update(i.end_reason for i in graph.interceptors if i.end_reason)
    reasons.add("completed")
    for reason in sorted(reasons):
        if not ID_NAME.match(reason):
            report.error("bad-id", f"end_reason {reason}", "end reasons are lower-case snake_case")
        if not graph.outcomes.matches(reason):
            report.warning("outcome-unmatched", f"end_reason {reason}",
                           "no outcome pattern matches it")
