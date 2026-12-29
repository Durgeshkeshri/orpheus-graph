"""Orpheus: a deterministic workflow graph for voice agents.

The public API is whatever this module exports.
"""

from orpheus_graph import adapters, formats, host, renderers, stores, testing, tool_schemas
from orpheus_graph.errors import (
    ActionDeliveryError,
    ConcurrencyError,
    ConditionError,
    FunctionNotFoundError,
    GraphBuildError,
    GraphMismatchError,
    GraphValidationError,
    HookError,
    HopLimitError,
    LoadError,
    OrpheusError,
    PlaceholderError,
    ReservedFeatureError,
    RetriesExhaustedError,
    SessionError,
    StuckError,
)
from orpheus_graph.flow import (
    Ask,
    Bool,
    Choice,
    Constant,
    Date,
    Decide,
    Duration,
    Finish,
    Float,
    Flow,
    GoBack,
    Int,
    Interrupt,
    Phone,
    Say,
    Str,
    Time,
    hook,
)
from orpheus_graph.formats import load, loads
from orpheus_graph.graph.builder import GraphBuilder, NodeHandle
from orpheus_graph.graph.condition import (
    C,
    Condition,
    ConstantRef,
    ContextRef,
    K,
    R,
    RuntimeRef,
    S,
    SlotRef,
    X,
)
from orpheus_graph.graph.content import Content, ContentRegistry, Directive
from orpheus_graph.graph.functions import FunctionRegistry
from orpheus_graph.graph.model import Graph
from orpheus_graph.graph.node import Edge, Interceptor, Node
from orpheus_graph.graph.outcome import OutcomeMap
from orpheus_graph.graph.slot import Slot
from orpheus_graph.host import Dialogue
from orpheus_graph.protocols import (
    ActionHandler,
    Clock,
    Renderer,
    ResolvedNode,
    Resolver,
    SessionStore,
    SlotSpec,
    Telemetry,
)
from orpheus_graph.resolvers import ResolverRegistry
from orpheus_graph.runtime.actions import Action, ClearTimer, Emit, End, Persist, SetTimer, Speak
from orpheus_graph.runtime.engine import Engine
from orpheus_graph.runtime.events import (
    Aborted,
    Event,
    ExternalEvent,
    NoResponse,
    Resumed,
    SlotBatch,
    SlotUpdate,
    SpeechCompleted,
    SpeechInterrupted,
    TimerFired,
    UserTurn,
)
from orpheus_graph.runtime.hooks import HookContext
from orpheus_graph.runtime.result import PromptPayload, StepResult
from orpheus_graph.runtime.session import Runtime, Session, SessionView, SlotRecord
from orpheus_graph.runtime.trace import Trace
from orpheus_graph.types import (
    STAY,
    BatchMode,
    Correction,
    Fail,
    FailFast,
    Goto,
    Hooks,
    MigrationPolicy,
    NodeHooks,
    NodeKind,
    NoResponsePolicy,
    Phase,
    Prefilled,
    Proceed,
    Return,
    Revisit,
    Scope,
    Signal,
    SkipEdge,
    SlotAcceptance,
    SlotType,
    Source,
    StepStatus,
)
from orpheus_graph.validation import Finding, Report, Severity

__version__ = "0.1.0.dev0"

__all__ = [
    "Ask", "Bool", "Choice", "Constant", "Date", "Decide", "Duration", "Finish", "Float", "Flow",
    "GoBack", "Int", "Interrupt", "Phone", "Say", "Str", "Time", "hook",
    "Aborted", "Action", "ActionDeliveryError", "ActionHandler", "ClearTimer", "Clock", "Emit",
    "End", "Engine", "Event",
    "ExternalEvent", "HookContext", "NoResponse", "Persist", "PromptPayload", "Renderer",
    "ResolvedNode", "Resolver", "ResolverRegistry", "Resumed", "Runtime", "Session",
    "SessionStore", "SessionView", "SetTimer", "SlotBatch", "SlotRecord", "SlotSpec", "SlotUpdate",
    "Speak", "SpeechCompleted", "SpeechInterrupted", "StepResult", "Telemetry", "TimerFired",
    "Trace", "UserTurn", "adapters", "formats", "host", "load", "loads", "renderers", "stores",
    "testing", "tool_schemas",
    "C", "K", "R", "S", "STAY", "X", "BatchMode", "ConcurrencyError", "Condition",
    "ConditionError", "ConstantRef", "Content", "ContentRegistry", "ContextRef", "Correction",
    "Dialogue", "Directive", "Edge", "Fail", "FailFast", "Finding", "FunctionNotFoundError",
    "FunctionRegistry", "Goto", "Graph", "GraphBuildError", "GraphBuilder", "GraphMismatchError",
    "GraphValidationError", "HookError", "Hooks", "HopLimitError", "Interceptor", "LoadError",
    "MigrationPolicy", "Node", "NodeHandle", "NodeHooks", "NodeKind", "NoResponsePolicy",
    "OrpheusError", "OutcomeMap", "Phase", "PlaceholderError", "Prefilled", "Proceed", "Report",
    "ReservedFeatureError", "RetriesExhaustedError", "Return", "Revisit", "RuntimeRef", "Scope",
    "SessionError", "Severity", "Signal", "SkipEdge", "Slot", "SlotAcceptance", "SlotRef",
    "SlotType", "Source", "StepStatus", "StuckError",
]
