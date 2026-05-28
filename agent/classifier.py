"""
Query Classifier (v4)
=====================
Classifies incoming financial questions by complexity to route them:
  - simple:    1-2 tool calls, single data source  → Fast ReAct
  - compound:  2-3 tool calls, single domain        → Plan-and-Execute
  - multi_hop: 3+ tool calls, cross-domain           → Plan-and-Execute + parallel

Uses keyword heuristics first (zero latency), with LLM fallback for ambiguous.
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


# ── Keyword patterns ──────────────────────────────────────────────────────────

# Patterns that signal multi-tool or multi-hop intent
_MULTI_HOP_SIGNALS = [
    r"\b(?:first|then|next|after that|finally|also|additionally)\b",
    r"\b(?:compare|versus|vs\.?|against|relative to)\b",
    r"\b(?:simulate|forecast|project)\b.*\b(?:and|then)\b",
    r"\b(?:historical|current)\b.*\b(?:forecast|project|simulate)\b",
]

_FORECAST_SIGNALS = [
    r"\b(?:forecast|predict|project|projection|next \d+ months)\b",
    r"\b(?:expected|projected|estimated) (?:revenue|expenses|cash)\b",
    r"\btrend\b.*\b(?:continue|forward|future)\b",
]

_SIMULATION_SIGNALS = [
    r"\b(?:simulat|mesa|what.?if|scenario|假设)\b",
    r"\b(?:assume|assuming|drop|increase|decline)\b.*\b\d+\s*%\b",
    r"\b(?:cash runway|risk flag|liquidity impact)\b",
]

_COMPOUND_SIGNALS = [
    r"\b(?:compare|breakdown|by (?:department|customer|month|quarter))\b",
    r"\b(?:top \d+|largest|highest|lowest)\b",
    r"\b(?:and which|and what|and how)\b",
]


@dataclass
class QueryClassification:
    """Result of classifying a user question."""
    complexity: str          # "simple" | "compound" | "multi_hop"
    estimated_tools: list[str]    # e.g., ["run_sql", "run_forecast"]
    estimated_steps: int     # expected number of tool calls
    parallel_groups: list[list[str]]  # groups of steps that can run in parallel
    confidence: float        # 0-1 classification confidence
    reasoning: str           # human-readable explanation
    needs_hitl: bool = False # whether this might trigger high-stakes gate


def classify_query(question: str) -> QueryClassification:
    """
    Classify a financial question by complexity.

    Uses purely heuristic analysis for zero-latency classification.
    No LLM call needed — patterns are well-defined for financial queries.
    """
    q = question.lower().strip()

    # ── Detect tool requirements ──────────────────────────────────
    tools_needed = []
    reasons = []

    # Always needs at least run_sql for data retrieval
    has_sql = True  # default: every query needs data
    tools_needed.append("run_sql")

    # Check for forecast signals
    has_forecast = any(re.search(p, q) for p in _FORECAST_SIGNALS)
    if has_forecast:
        tools_needed.append("run_forecast")
        reasons.append("forecast keywords detected")

    # Check for simulation signals
    has_simulation = any(re.search(p, q) for p in _SIMULATION_SIGNALS)
    if has_simulation:
        tools_needed.append("run_simulation")
        reasons.append("simulation/what-if keywords detected")

    # Check for multi-hop signals
    has_multi_hop = any(re.search(p, q) for p in _MULTI_HOP_SIGNALS)

    # Check for compound signals (multiple sub-questions)
    has_compound = any(re.search(p, q) for p in _COMPOUND_SIGNALS)

    # ── Determine complexity ──────────────────────────────────────
    unique_tools = list(dict.fromkeys(tools_needed))  # preserve order, deduplicate

    if len(unique_tools) >= 3 or (has_multi_hop and len(unique_tools) >= 2):
        complexity = "multi_hop"
        reasons.append(f"uses {len(unique_tools)} tool types with cross-domain intent")
    elif len(unique_tools) >= 2 or has_compound or has_multi_hop:
        complexity = "compound"
        reasons.append(f"uses {len(unique_tools)} tool types or has compound structure")
    else:
        complexity = "simple"
        reasons.append("single tool, straightforward data retrieval")

    # ── Estimate steps ────────────────────────────────────────────
    # Each unique tool is at least 1 step; compound adds SQL sub-queries
    estimated_steps = len(unique_tools)
    if has_compound and "run_sql" in unique_tools:
        estimated_steps += 1  # likely needs 2+ SQL queries
    if has_multi_hop:
        estimated_steps += 1  # cross-referencing step

    # ── Detect parallel opportunities ─────────────────────────────
    parallel_groups = []
    if complexity in ("compound", "multi_hop"):
        # SQL sub-queries for comparison can often run in parallel
        if re.search(r"\b(?:compare|versus|vs\.?|against|actual.*budget|budget.*actual)\b", q):
            parallel_groups.append(["run_sql:actual_data", "run_sql:budget_data"])
            reasons.append("parallel: actual vs budget sub-queries")

        if has_forecast and has_sql:
            # Historical data + forecast can overlap
            parallel_groups.append(["run_sql:historical", "run_forecast:projection"])
            reasons.append("parallel: historical + forecast")

    # ── HITL detection ────────────────────────────────────────────
    needs_hitl = False
    if has_simulation:
        needs_hitl = True
        reasons.append("HITL: simulation results may affect decisions >$1M")
    if re.search(r"\$\s*[\d,]+\s*(?:M|million|B|billion)", q, re.IGNORECASE):
        needs_hitl = True
        reasons.append("HITL: query references large dollar amounts")

    confidence = 0.85 if complexity == "simple" else 0.70

    logger.info(
        f"QueryClassifier: '{q[:50]}' → {complexity} "
        f"(tools={unique_tools}, steps≈{estimated_steps}, "
        f"parallel={len(parallel_groups)}, hitl={needs_hitl})"
    )

    return QueryClassification(
        complexity=complexity,
        estimated_tools=unique_tools,
        estimated_steps=estimated_steps,
        parallel_groups=parallel_groups,
        confidence=confidence,
        reasoning="; ".join(reasons),
        needs_hitl=needs_hitl,
    )
