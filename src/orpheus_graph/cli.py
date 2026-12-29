"""The ``orpheus`` command line.

Commands: ``validate``, ``viz``, ``ui``, ``simulate``, ``replay`` and ``export-tools``. Graph
files name functions only by registered name; ``--functions package.module:registry`` points at a
``FunctionRegistry`` you wrote, which is imported because you asked for it on the command line.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from orpheus_graph.errors import OrpheusError
from orpheus_graph.formats.files import load_builder
from orpheus_graph.formats.mermaid import to_mermaid
from orpheus_graph.graph.functions import FunctionRegistry
from orpheus_graph.graph.model import Graph
from orpheus_graph.testing.coverage import Coverage
from orpheus_graph.testing.replay import replay
from orpheus_graph.testing.simulator import Simulator, load_scenarios
from orpheus_graph.tool_schemas import PROVIDERS, slot_tool


def _registry(spec: str | None) -> FunctionRegistry | None:
    if spec is None:
        return None
    module_name, _, attribute = spec.partition(":")
    if not module_name or not attribute:
        raise OrpheusError("--functions must look like package.module:registry")
    registry = getattr(importlib.import_module(module_name), attribute, None)
    if not isinstance(registry, FunctionRegistry):
        raise OrpheusError(f"{spec} is not a FunctionRegistry")
    return registry


def _graph(args: argparse.Namespace):  # type: ignore[no-untyped-def]
    return load_builder(args.graph, _registry(args.functions), args.content).freeze()


def _flow_graph(spec: str) -> Graph:
    """``package.module:Name`` where Name is a ``Flow`` class or a frozen ``Graph``."""
    module_name, _, attribute = spec.partition(":")
    found = getattr(importlib.import_module(module_name), attribute, None)
    graph = getattr(found, "graph", found)
    if not isinstance(graph, Graph):
        raise OrpheusError(f"{spec} is not a Flow class or a Graph")
    return graph


def _cmd_ui(args: argparse.Namespace) -> int:
    from orpheus_graph.ui import serve

    target = args.graph
    if ":" in target and not Path(target).exists():
        sys.path.insert(0, str(Path.cwd()))          # so `examples.x.flow:Name` resolves from here
        graph = _flow_graph(target)
        serve(lambda: graph, args.port, not args.no_open)
    else:
        registry, content = _registry(args.functions), args.content
        serve(lambda: load_builder(target, registry, content).freeze(), args.port,
              not args.no_open)
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    report = load_builder(args.graph, _registry(args.functions), args.content).validate()
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        for finding in report:
            print(finding)
        print(report.summary().splitlines()[0])
    return 0 if report.ok else 1


def _cmd_viz(args: argparse.Namespace) -> int:
    print(to_mermaid(_graph(args)), end="")
    return 0


def _cmd_simulate(args: argparse.Namespace) -> int:
    graph = _graph(args)
    simulator = Simulator(graph)
    coverage = Coverage(graph)
    failed = 0
    for scenario in load_scenarios(args.scenario):
        problems = simulator.check(scenario)
        coverage.add(simulator.run(scenario.events))
        print(f"{'FAIL' if problems else 'ok  '} {scenario.name}")
        for problem in problems:
            print(f"     {problem}")
        failed += bool(problems)
    report = coverage.report()
    print(report)
    if failed:
        return 1
    return 0 if report.ok(args.min_coverage) else 1


def _cmd_replay(args: argparse.Namespace) -> int:
    report = replay(_graph(args), Path(args.log), stop_at_first=not args.all)
    print(report)
    for difference in report.differences[1:]:
        print(f"  also {difference}")
    return 0 if report.ok else 1


def _cmd_export_tools(args: argparse.Namespace) -> int:
    print(json.dumps(slot_tool(_graph(args), args.provider), indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="orpheus", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str, function, graph_option: bool = True):  # type: ignore[no-untyped-def]
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(run=function)
        if graph_option:
            sub.add_argument("graph", help="a .json, .yaml or .yml graph file")
        sub.add_argument("--functions", help="package.module:registry (a FunctionRegistry)")
        sub.add_argument("--content", help="a separate content file")
        return sub

    validate = add("validate", "check a graph and list every finding", _cmd_validate)
    validate.add_argument("--json", action="store_true", help="print findings as JSON")
    add("viz", "draw a graph as a Mermaid flowchart", _cmd_viz)
    ui = add("ui", "open a page that draws the graph (a file, or module:FlowClass)", _cmd_ui)
    ui.add_argument("--port", type=int, default=8765, help="port on this machine (0 = any free)")
    ui.add_argument("--no-open", action="store_true", help="do not open the browser")
    simulate = add("simulate", "run scenarios with no model", _cmd_simulate)
    simulate.add_argument("--scenario", required=True, help="a scenario file")
    simulate.add_argument("--min-coverage", type=float, default=0.0,
                          help="fail below this coverage, 0 to 1")
    replay_cmd = add("replay", "replay a recorded event log", _cmd_replay, graph_option=False)
    replay_cmd.add_argument("log", help="an event log (.jsonl)")
    replay_cmd.add_argument("--graph", required=True, help="the graph to replay against")
    replay_cmd.add_argument("--all", action="store_true", help="report every difference")
    export = add("export-tools", "print the slot tool the model calls", _cmd_export_tools)
    export.add_argument("--provider", default="gemini", choices=PROVIDERS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except OrpheusError as exc:
        print(f"orpheus: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
