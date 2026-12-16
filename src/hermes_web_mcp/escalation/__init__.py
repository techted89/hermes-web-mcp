"""Escalation package."""

from .router import (
    TieredExecutor,
    EngineTier,
    RouteDecision,
    EscalationResult,
    tiered_executor,
    route_and_execute,
    classify_target,
    get_routing_decision,
    Tier1CurlCffi,
    Tier2Camoucat,
    Tier3Camouwolf,
    Tier3Patchright,
    TargetClassification,
)

__all__ = [
    "TieredExecutor",
    "EngineTier",
    "RouteDecision",
    "EscalationResult",
    "tiered_executor",
    "route_and_execute",
    "classify_target",
    "get_routing_decision",
    "Tier1CurlCffi",
    "Tier2Camoucat",
    "Tier3Camouwolf",
    "Tier3Patchright",
    "TargetClassification",
]
