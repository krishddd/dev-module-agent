"""
Strategic Planner (v4)
======================
Generates a multi-step execution plan for compound/multi-hop queries.

The planner uses a stronger model (PLANNER_MODEL, default qwen3:14b) to
decompose a complex financial question into an ordered list of tool calls,
identifying dependencies and parallelization opportunities.

The plan is then handed to the orchestrator for step-by-step execution,
with optional re-planning if a step fails or returns unexpected results.
"""

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from config.settings import settings
from agent.classifier import QueryClassification

logger = logging.getLogger(__name__)


@dataclass
class PlanStep:
    """A single step in the execution plan."""
    step_id: int
    tool: str                     # run_sql | run_forecast | run_simulation | SYNTHESIZE
    goal: str                     # natural-language description
    input_hint: dict              # suggested action_input for the tool
    depends_on: list[int] = field(default_factory=list)  # step_ids this depends on
    parallel_group: Optional[int] = None  # steps with same group can run concurrently
    status: str = "pending"       # pending | running | done | failed | skipped


@dataclass
class ExecutionPlan:
    """Complete execution plan for a query."""
    question: str
    classification: QueryClassification
    steps: list[PlanStep]
    estimated_total_time_s: int
    plan_reasoning: str
    created_at: str = ""


# ── Planning System Prompt ────────────────────────────────────────────────────

_PLAN_SYSTEM = """You are a senior financial operations planner. Your job is to decompose a complex financial question into a precise, ordered sequence of tool calls.

/no_think

Available tools:
1. run_sql: Query DuckDB database with natural-language questions. Input: {"question": "plain English question about historical/current financial data"}
2. run_forecast: Prophet time-series forecast. Input: {"metric": "revenue|expenses|cash_flow", "periods": 6, "question": "what to forecast"}
3. run_simulation: MESA agent-based simulator. Input: {"months": 12, "revenue_growth": -0.15, "expense_increase": 0.05, "new_hires": 0, "new_hire_salary": 0, "ar_collection_rate": 0.85}
4. lookup_external: Search Wikipedia/Wikidata for industry context. Input: {"query": "search term", "type": "company|industry|term"}

Rules:
- Break the question into the MINIMUM number of tool calls needed.
- If two data queries are INDEPENDENT (no data dependency), mark them with the same "parallel_group" number.
- If step B needs data from step A, set depends_on=[A's step_id].
- run_sql questions MUST be plain English — NO SQL syntax.
- The final step should always be step_id=99, tool="SYNTHESIZE".
- Include specific parameters from the user's question (percentages, time periods, etc).

Output ONLY a JSON object:
{
  "steps": [
    {"step_id": 1, "tool": "run_sql", "goal": "...", "input_hint": {...}, "depends_on": [], "parallel_group": 1},
    {"step_id": 2, "tool": "run_sql", "goal": "...", "input_hint": {...}, "depends_on": [], "parallel_group": 1},
    {"step_id": 3, "tool": "run_forecast", "goal": "...", "input_hint": {...}, "depends_on": [1]},
    {"step_id": 99, "tool": "SYNTHESIZE", "goal": "...", "input_hint": {}, "depends_on": [1,2,3]}
  ],
  "reasoning": "Brief explanation of the plan strategy"
}
"""


class StrategicPlanner:
    """
    Generates execution plans for compound/multi-hop financial queries.

    Uses the PLANNER_MODEL (stronger model) for plan generation,
    while actual tool execution uses the EXECUTOR_MODEL.
    """

    def __init__(self, llm):
        self.llm = llm
        self.planner_model = settings.PLANNER_MODEL
        logger.info(f"StrategicPlanner initialized with model={self.planner_model}")

    def create_plan(
        self,
        question: str,
        classification: QueryClassification,
    ) -> ExecutionPlan:
        """
        Generate an execution plan for a complex query.

        Args:
            question:       The original user question.
            classification: Output from the query classifier.

        Returns:
            An ExecutionPlan with ordered, dependency-aware steps.
        """
        t0 = time.monotonic()

        prompt = (
            f"QUESTION: {question}\n\n"
            f"CLASSIFICATION: complexity={classification.complexity}, "
            f"tools_needed={classification.estimated_tools}, "
            f"estimated_steps={classification.estimated_steps}\n\n"
            f"Generate the execution plan JSON:"
        )

        try:
            raw = self.llm.generate(
                prompt=prompt,
                system=_PLAN_SYSTEM,
                temperature=0.1,
                max_tokens=2500,
                model=self.planner_model,
            )
            # Retry once if response is empty (qwen3 may burn tokens on thinking)
            if not raw.strip():
                logger.warning("StrategicPlanner got empty response, retrying...")
                raw = self.llm.generate(
                    prompt=f"Output ONLY the JSON plan, no reasoning.\n\n{prompt}",
                    system=_PLAN_SYSTEM,
                    temperature=0.2,
                    max_tokens=2500,
                    model=self.planner_model,
                )
            plan_data = self._parse_plan(raw)
        except Exception as exc:
            logger.warning(f"Strategic planner LLM call failed: {exc}")
            plan_data = self._fallback_plan(question, classification)

        latency_ms = int((time.monotonic() - t0) * 1000)

        # Build PlanStep objects
        steps = []
        for s in plan_data.get("steps", []):
            steps.append(PlanStep(
                step_id=s.get("step_id", len(steps) + 1),
                tool=s.get("tool", "run_sql"),
                goal=s.get("goal", ""),
                input_hint=s.get("input_hint", {}),
                depends_on=s.get("depends_on", []),
                parallel_group=s.get("parallel_group"),
            ))

        # Ensure SYNTHESIZE step exists
        if not any(s.tool == "SYNTHESIZE" for s in steps):
            steps.append(PlanStep(
                step_id=99,
                tool="SYNTHESIZE",
                goal=f"Synthesize all findings into an executive report for: {question[:60]}",
                input_hint={},
                depends_on=[s.step_id for s in steps],
            ))

        plan = ExecutionPlan(
            question=question,
            classification=classification,
            steps=steps,
            estimated_total_time_s=len(steps) * 90,  # rough: 90s per step
            plan_reasoning=plan_data.get("reasoning", ""),
        )

        logger.info(
            f"StrategicPlanner: {len(steps)} steps planned in {latency_ms}ms "
            f"(parallel_groups={set(s.parallel_group for s in steps if s.parallel_group)})"
        )
        return plan

    def replan(
        self,
        original_plan: ExecutionPlan,
        failed_step: PlanStep,
        error: str,
        completed_results: dict,
    ) -> ExecutionPlan:
        """
        Re-plan after a step failure.

        Generates a new plan that takes into account what already succeeded
        and what failed, adapting the remaining steps.
        """
        completed_summary = "\n".join(
            f"  Step {sid}: DONE — {r.get('summary', '')[:100]}"
            for sid, r in completed_results.items()
        )

        prompt = (
            f"ORIGINAL QUESTION: {original_plan.question}\n\n"
            f"COMPLETED STEPS:\n{completed_summary}\n\n"
            f"FAILED STEP {failed_step.step_id} ({failed_step.tool}): "
            f"{failed_step.goal}\n"
            f"ERROR: {error}\n\n"
            f"REMAINING STEPS: {[s.step_id for s in original_plan.steps if s.status == 'pending']}\n\n"
            f"Generate a REVISED plan that:\n"
            f"1. Keeps completed work\n"
            f"2. Works around the failure (rephrase the query, try different approach)\n"
            f"3. Still answers the original question\n\n"
            f"Generate the revised plan JSON:"
        )

        try:
            raw = self.llm.generate(
                prompt=prompt,
                system=_PLAN_SYSTEM,
                temperature=0.2,
                max_tokens=1500,
                model=self.planner_model,
            )
            plan_data = self._parse_plan(raw)
        except Exception as exc:
            logger.warning(f"Re-planning failed: {exc}, skipping failed step")
            # Simple recovery: skip the failed step and continue
            failed_step.status = "skipped"
            return original_plan

        steps = []
        for s in plan_data.get("steps", []):
            steps.append(PlanStep(
                step_id=s.get("step_id", len(steps) + 1),
                tool=s.get("tool", "run_sql"),
                goal=s.get("goal", ""),
                input_hint=s.get("input_hint", {}),
                depends_on=s.get("depends_on", []),
                parallel_group=s.get("parallel_group"),
            ))

        if not any(s.tool == "SYNTHESIZE" for s in steps):
            steps.append(PlanStep(
                step_id=99, tool="SYNTHESIZE",
                goal="Synthesize available findings",
                input_hint={}, depends_on=[s.step_id for s in steps],
            ))

        return ExecutionPlan(
            question=original_plan.question,
            classification=original_plan.classification,
            steps=steps,
            estimated_total_time_s=len(steps) * 90,
            plan_reasoning=f"REPLANNED after step {failed_step.step_id} failed: "
                          + plan_data.get("reasoning", ""),
        )

    # ── Private ───────────────────────────────────────────────────────────────

    def _parse_plan(self, raw: str) -> dict:
        """Extract JSON plan from LLM output, with truncation repair."""
        text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        text = re.sub(r"^```(?:json)?\s*", "", text).strip()
        text = re.sub(r"\s*```$", "", text).strip()

        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match:
            text = match.group(0)

        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            logger.warning(f"Plan JSON parse failed: {exc}\nRaw: {raw[:500]}")

            # ── Attempt to repair truncated JSON ─────────────────────
            # The LLM often runs out of num_predict mid-object.
            # Find the last complete step object and close the JSON.
            repaired = self._repair_truncated_json(text)
            if repaired:
                try:
                    parsed = json.loads(repaired)
                    logger.info(f"Plan JSON repaired successfully ({len(parsed.get('steps', []))} steps)")
                    return parsed
                except json.JSONDecodeError:
                    pass

            logger.error("Plan JSON repair also failed — using fallback plan")
            return {"steps": [], "reasoning": "parse_failed"}

    @staticmethod
    def _repair_truncated_json(text: str) -> str | None:
        """
        Attempt to repair truncated JSON by finding the last complete object
        in a steps array and closing all brackets.

        Handles common truncation patterns like:
          {"steps": [{...}, {"step  →  {"steps": [{...}], "reasoning": "truncated"}
        """
        # Find the steps array start
        steps_match = re.search(r'"steps"\s*:\s*\[', text)
        if not steps_match:
            return None

        # Find all complete step objects (balanced braces)
        steps_start = steps_match.end()
        complete_steps = []
        depth = 0
        obj_start = None

        for i, ch in enumerate(text[steps_start:], start=steps_start):
            if ch == '{':
                if depth == 0:
                    obj_start = i
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0 and obj_start is not None:
                    complete_steps.append(text[obj_start:i + 1])
                    obj_start = None
            elif ch == ']' and depth == 0:
                break  # end of steps array

        if not complete_steps:
            return None

        # Rebuild with only complete steps
        steps_json = ", ".join(complete_steps)
        return f'{{"steps": [{steps_json}], "reasoning": "truncated — repaired"}}'

    def _fallback_plan(
        self,
        question: str,
        classification: QueryClassification,
    ) -> dict:
        """
        Generate a basic plan from the classifier output when LLM fails.
        """
        steps = []
        step_id = 1

        for tool in classification.estimated_tools:
            steps.append({
                "step_id": step_id,
                "tool": tool,
                "goal": f"Use {tool} to answer: {question[:80]}",
                "input_hint": self._default_input(tool, question),
                "depends_on": list(range(1, step_id)) if step_id > 1 else [],
            })
            step_id += 1

        steps.append({
            "step_id": 99,
            "tool": "SYNTHESIZE",
            "goal": "Combine all results into a report",
            "input_hint": {},
            "depends_on": [s["step_id"] for s in steps],
        })

        return {
            "steps": steps,
            "reasoning": "Fallback plan: one step per detected tool",
        }

    @staticmethod
    def _default_input(tool: str, question: str) -> dict:
        """Generate sensible default input for a tool from the question."""
        if tool == "run_sql":
            return {"question": question}
        elif tool == "run_forecast":
            # Detect the most relevant metric from the question
            q = question.lower()
            metric = "revenue"  # default
            if any(kw in q for kw in ["expense", "cost", "opex", "operating"]):
                metric = "expenses"
            elif any(kw in q for kw in ["cash", "liquidity", "runway"]):
                metric = "cash_flow"
            elif any(kw in q for kw in ["profit", "margin", "earnings", "net income"]):
                metric = "profit"
            elif any(kw in q for kw in ["receivable", "ar ", "collection"]):
                metric = "ar_collections"
            elif any(kw in q for kw in ["payable", "ap ", "payment"]):
                metric = "ap_payments"
            # Detect period from question (default 6 months)
            periods = 6
            import re as _re
            period_match = _re.search(r"(\d+)\s*months?", q)
            if period_match:
                periods = min(int(period_match.group(1)), 12)
            return {"metric": metric, "periods": periods, "question": question}
        elif tool == "run_simulation":
            return {"months": 12}
        elif tool == "lookup_external":
            return {"query": question[:50], "type": "industry"}
        return {}
