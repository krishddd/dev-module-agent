"""
Agent Orchestrator (v4)
=======================
Implements a hybrid Plan-and-Execute / ReAct orchestration loop for
multi-step financial analysis.

v4 Architecture:
  1. CLASSIFY  — Determine query complexity (simple/compound/multi_hop)
  2. PLAN      — For compound+ queries, generate a strategic execution plan
  3. EXECUTE   — Run plan steps with parallel execution for independent steps
  4. CRITIQUE  — Financial critic reviews each tool output
  5. HITL GATE — Pause for human confirmation on high-stakes results
  6. SYNTHESIZE — Fuse all findings into an executive report
  7. SNAPSHOT  — Save everything with dynamic metadata

Design principles:
  - Zero modifications to the underlying pipeline / forecaster / simulator.
  - Dual timeouts: per-tool (AGENT_TOOL_TIMEOUT_SECONDS) and
    global wall-clock (AGENT_TOTAL_TIMEOUT_SECONDS).
  - True live SSE streaming via queue.Queue + always-fired sentinel.
  - Deduplication guard: rejects repeated {action, action_input} pairs.
  - Graceful failure: tool errors become observations, loop continues.
  - Multi-model routing: stronger model for planning, lighter for execution.
"""

import asyncio
import json
import logging
import os
import queue
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime
from typing import Any, Optional

from config.settings import settings
from agent.planner_prompt import PLANNER_SYSTEM_PROMPT
from agent.synthesizer import Synthesizer
from agent.classifier import classify_query, QueryClassification
from agent.strategic_planner import StrategicPlanner, ExecutionPlan, PlanStep
from agent.critic import FinancialCritic, CriticVerdict
from agent.tools.wiki_lookup import lookup_external

logger = logging.getLogger(__name__)

# ── Action parsing helpers ────────────────────────────────────────────────────

def _strip_think(text: str) -> str:
    """Remove <think>...</think> blocks emitted by qwen3:8b."""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return cleaned


def _extract_action(text: str) -> Optional[dict]:
    """
    Find the first JSON block in the model output and parse it as an action.
    Uses bracket counting to ensure safe, non-greedy JSON extraction even if
    the LLM hallucinates trailing context or forgets markdown fences.
    """
    # 1. Try explicit markdown fences first
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence_match:
        try:
            return json.loads(fence_match.group(1))
        except json.JSONDecodeError:
            pass

    # 2. Fall back to robust bracket-counting
    start_idx = text.find('{')
    if start_idx != -1:
        count = 0
        for i, char in enumerate(text[start_idx:]):
            if char == '{':
                count += 1
            elif char == '}':
                count -= 1
                if count == 0:
                    candidate = text[start_idx:start_idx + i + 1]
                    try:
                        return json.loads(candidate)
                    except json.JSONDecodeError:
                        break
    return None


# ── Orchestrator ──────────────────────────────────────────────────────────────

class AgentOrchestrator:
    """
    v4 hybrid orchestrator: Plan-and-Execute for complex queries,
    fast ReAct for simple ones.

    Args:
        pipeline:   Initialized FinancialPipeline instance.
        forecaster: Initialized ProphetForecaster instance (or None).
        simulator:  Initialized FinancialSimulator instance (or None).
        llm:        Initialized OllamaLLM instance.
        scanner:    Initialized SecurityScanner instance.
    """

    def __init__(self, pipeline, forecaster, simulator, llm, scanner) -> None:
        self.pipeline    = pipeline
        self.forecaster  = forecaster
        self.simulator   = simulator
        self.llm         = llm
        self.scanner     = scanner
        self.synthesizer = Synthesizer(llm=llm)
        self.critic      = FinancialCritic()
        self.planner     = StrategicPlanner(llm=llm)


    # ── Public entry point ────────────────────────────────────────────────────

    def run(self, question: str, max_steps: int, event_queue: queue.Queue) -> None:
        """
        v4 entry point: Classify → Plan/ReAct → Execute → Critique → Synthesize.

        Simple queries go through fast ReAct (1-2 steps).
        Compound/multi_hop queries get a strategic plan with parallel execution.
        """
        scratchpad: list[dict] = []
        partial = False
        exit_reason = "complete"
        start_time = time.monotonic()

        # Compute slug ONCE from the main question
        self._current_slug = self._question_slug(question)

        # ── Step 0: Classify query complexity ─────────────────────
        classification = classify_query(question)
        event_queue.put({
            "type": "classification",
            "complexity": classification.complexity,
            "estimated_tools": classification.estimated_tools,
            "estimated_steps": classification.estimated_steps,
            "parallel_groups": len(classification.parallel_groups),
            "needs_hitl": classification.needs_hitl,
        })

        # Track seen {action, action_input} tuples for deduplication
        seen_actions: set[str] = set()

        try:
            # ── Route: simple → ReAct, compound/multi_hop → Plan-and-Execute
            if classification.complexity == "simple":
                self._run_react(
                    question, max_steps, event_queue,
                    scratchpad, seen_actions, start_time,
                )
            else:
                self._run_planned(
                    question, max_steps, event_queue,
                    scratchpad, seen_actions, start_time,
                    classification,
                )

            # Check exit state
            if scratchpad and scratchpad[-1].get("type") == "timeout":
                partial = True
                exit_reason = "total_timeout"
            elif not any(
                s.get("action") == "FINAL_ANSWER"
                for s in scratchpad if s.get("type") == "action"
            ):
                partial = True
                exit_reason = "max_steps"

            # ── Synthesis ──────────────────────────────────────────
            event_queue.put({"type": "synthesizing"})
            report = self.synthesizer.synthesize(question, scratchpad, partial=partial)

            # ── Monolithic snapshot ────────────────────────────────
            snap_id = self._write_snapshot(question, scratchpad, report, exit_reason)
            report["snapshot_id"] = snap_id

            event_queue.put({"type": "report", "report": report})

        except Exception as exc:
            logger.exception(f"AgentOrchestrator unhandled exception: {exc}")
            event_queue.put({"type": "error", "source": "orchestrator", "error": str(exc)})

        finally:
            event_queue.put({
                "type": "done",
                "partial": partial,
                "exit_reason": exit_reason,
            })

    # ── Simple ReAct path (v3 compatible) ─────────────────────────────────────

    def _run_react(
        self,
        question: str,
        max_steps: int,
        event_queue: queue.Queue,
        scratchpad: list[dict],
        seen_actions: set[str],
        start_time: float,
    ) -> None:
        """Fast ReAct loop for simple queries — preserved from v3."""
        for step_num in range(1, max_steps + 1):
            elapsed = time.monotonic() - start_time
            if elapsed > settings.AGENT_TOTAL_TIMEOUT_SECONDS:
                logger.warning(f"Agent global timeout at step {step_num}.")
                scratchpad.append({"type": "timeout"})
                event_queue.put({
                    "type": "timeout",
                    "message": f"Global timeout ({settings.AGENT_TOTAL_TIMEOUT_SECONDS}s) reached.",
                    "step": step_num,
                })
                return

            # Planning call
            try:
                thought, action_dict, metrics = self._plan(question, scratchpad)
            except Exception as exc:
                logger.error(f"Planning failed at step {step_num}: {exc}")
                err_msg = str(exc)
                if "Could not parse ACTION" in err_msg:
                    err_msg += "\nYou MUST output a THOUGHT + JSON block."
                scratchpad.append({"type": "error", "action": "_plan", "error": err_msg})
                event_queue.put({"type": "error", "step": step_num, "source": "_plan", "error": err_msg})
                continue

            event_queue.put({"type": "thought", "step": step_num, "content": thought, "metrics": metrics})
            scratchpad.append({"type": "thought", "content": thought, "metrics": metrics})

            action = action_dict.get("action", "")
            action_input = action_dict.get("action_input", {})

            if action == "FINAL_ANSWER":
                event_queue.put({"type": "action", "step": step_num, "action": "FINAL_ANSWER", "action_input": {}})
                scratchpad.append({"type": "action", "action": "FINAL_ANSWER", "action_input": {}})
                return

            event_queue.put({"type": "action", "step": step_num, "action": action, "action_input": action_input})
            scratchpad.append({"type": "action", "action": action, "action_input": action_input})

            # Dedup
            dedup_key = json.dumps({"action": action, "action_input": action_input}, sort_keys=True)
            if dedup_key in seen_actions:
                obs = f"Duplicate call to '{action}'. Use existing observation."
                scratchpad.append({"type": "observation", "action": action, "result": {"summary": obs}})
                event_queue.put({"type": "observation", "step": step_num, "action": action, "summary": obs, "deduplicated": True})
                continue
            seen_actions.add(dedup_key)

            # Tool dispatch + critic
            result = self._dispatch_tool(action, action_input, step_num, event_queue)
            verdict = self.critic.review(action, action_input, result, question)
            result["critic_verdict"] = {
                "passed": verdict.passed, "severity": verdict.severity,
                "issues": verdict.issues, "suggestions": verdict.suggestions,
            }

            # HITL gate
            if verdict.triggers_hitl and settings.HITL_ENABLED:
                event_queue.put({
                    "type": "hitl_gate",
                    "step": step_num,
                    "action": action,
                    "amount": verdict.max_dollar_amount,
                    "issues": verdict.issues,
                    "message": f"High-stakes result (${verdict.max_dollar_amount:,.0f}). Review recommended.",
                })

            scratchpad.append({"type": "observation", "action": action, "result": result})
            summary = result.get("summary", "") if isinstance(result, dict) else str(result)[:300]
            event_queue.put({"type": "observation", "step": step_num, "action": action, "summary": summary})

        # Loop exhausted
        event_queue.put({"type": "max_steps", "message": f"Max steps ({max_steps}) reached."})

    # ── Plan-and-Execute path (v4 new) ────────────────────────────────────────

    def _run_planned(
        self,
        question: str,
        max_steps: int,
        event_queue: queue.Queue,
        scratchpad: list[dict],
        seen_actions: set[str],
        start_time: float,
        classification: QueryClassification,
    ) -> None:
        """
        Plan-and-Execute for compound/multi_hop queries.

        1. Generate strategic plan
        2. Execute steps (parallel for independent, sequential for dependent)
        3. Critique each result
        4. Re-plan if a step fails
        """
        # ── Generate plan ─────────────────────────────────────────
        event_queue.put({"type": "planning", "message": "Generating strategic execution plan..."})
        plan = self.planner.create_plan(question, classification)

        event_queue.put({
            "type": "plan",
            "steps": [
                {"step_id": s.step_id, "tool": s.tool, "goal": s.goal,
                 "depends_on": s.depends_on, "parallel_group": s.parallel_group}
                for s in plan.steps
            ],
            "reasoning": plan.plan_reasoning,
        })

        scratchpad.append({
            "type": "thought",
            "content": f"Strategic plan: {plan.plan_reasoning}. "
                       f"Executing {len(plan.steps)} steps.",
            "metrics": {"plan_steps": len(plan.steps)},
        })

        # ── Execute plan steps ────────────────────────────────────
        completed_results: dict[int, dict] = {}
        step_counter = 0

        # Group steps by execution wave (parallel groups + dependencies)
        waves = self._build_execution_waves(plan)

        for wave_idx, wave in enumerate(waves):
            elapsed = time.monotonic() - start_time
            if elapsed > settings.AGENT_TOTAL_TIMEOUT_SECONDS:
                scratchpad.append({"type": "timeout"})
                event_queue.put({
                    "type": "timeout",
                    "message": f"Global timeout reached during wave {wave_idx + 1}.",
                })
                return

            if len(wave) == 1:
                # Sequential execution
                plan_step = wave[0]
                if plan_step.tool == "SYNTHESIZE":
                    continue  # synthesis handled in run()

                step_counter += 1
                result = self._execute_plan_step(
                    plan_step, question, step_counter, event_queue, scratchpad, seen_actions,
                )
                completed_results[plan_step.step_id] = result

            else:
                # ── Parallel execution (or sequential fallback) ───
                if not settings.PARALLEL_PIPELINE_ENABLED:
                    # Sequential fallback: run wave steps one-by-one
                    # to avoid GPU contention on single-GPU setups.
                    event_queue.put({
                        "type": "parallel_start",
                        "wave": wave_idx + 1,
                        "steps": [s.step_id for s in wave],
                        "message": f"Running {len(wave)} steps sequentially (parallel disabled)...",
                    })
                    for plan_step in wave:
                        if plan_step.tool == "SYNTHESIZE":
                            continue
                        step_counter += 1
                        result = self._execute_plan_step(
                            plan_step, question, step_counter, event_queue, scratchpad, seen_actions,
                        )
                        completed_results[plan_step.step_id] = result
                else:
                    event_queue.put({
                        "type": "parallel_start",
                        "wave": wave_idx + 1,
                        "steps": [s.step_id for s in wave],
                        "message": f"Running {len(wave)} steps in parallel...",
                    })

                    # Scale timeout by wave size: parallel pipelines share
                    # the Ollama GPU, each LLM call takes ~N× longer.
                    wave_timeout = settings.AGENT_TOOL_TIMEOUT_SECONDS * len(wave)

                    with ThreadPoolExecutor(max_workers=len(wave)) as pool:
                        futures = {}
                        for plan_step in wave:
                            if plan_step.tool == "SYNTHESIZE":
                                continue
                            step_counter += 1
                            step_num = step_counter
                            futures[pool.submit(
                                self._execute_plan_step,
                                plan_step, question, step_num, event_queue, scratchpad, seen_actions,
                            )] = plan_step

                        for future in futures:
                            plan_step = futures[future]
                            try:
                                result = future.result(timeout=wave_timeout)
                                completed_results[plan_step.step_id] = result
                            except FuturesTimeout:
                                result = {"summary": f"Step {plan_step.step_id} timed out.", "error": "timeout"}
                                completed_results[plan_step.step_id] = result

                event_queue.put({
                    "type": "parallel_done",
                    "wave": wave_idx + 1,
                    "completed": list(completed_results.keys()),
                })

    def _execute_plan_step(
        self,
        plan_step: PlanStep,
        question: str,
        step_num: int,
        event_queue: queue.Queue,
        scratchpad: list[dict],
        seen_actions: set[str],
    ) -> dict:
        """Execute a single plan step and apply critic review."""
        action = plan_step.tool
        action_input = plan_step.input_hint

        # Emit thought (the plan goal)
        event_queue.put({
            "type": "thought", "step": step_num,
            "content": f"Plan step {plan_step.step_id}: {plan_step.goal}",
            "metrics": {"plan_step_id": plan_step.step_id},
        })
        scratchpad.append({
            "type": "thought",
            "content": f"Plan step {plan_step.step_id}: {plan_step.goal}",
            "metrics": {"plan_step_id": plan_step.step_id},
        })

        # Emit action
        event_queue.put({"type": "action", "step": step_num, "action": action, "action_input": action_input})
        scratchpad.append({"type": "action", "action": action, "action_input": action_input})

        # Dedup check
        dedup_key = json.dumps({"action": action, "action_input": action_input}, sort_keys=True)
        if dedup_key in seen_actions:
            obs = f"Duplicate: '{action}' already called with same inputs."
            result = {"summary": obs}
            scratchpad.append({"type": "observation", "action": action, "result": result})
            event_queue.put({"type": "observation", "step": step_num, "action": action, "summary": obs, "deduplicated": True})
            return result
        seen_actions.add(dedup_key)

        # Dispatch tool
        result = self._dispatch_tool(action, action_input, step_num, event_queue)

        # Critic review
        verdict = self.critic.review(action, action_input, result, question)
        result["critic_verdict"] = {
            "passed": verdict.passed, "severity": verdict.severity,
            "issues": verdict.issues, "suggestions": verdict.suggestions,
        }

        if verdict.severity == "warning":
            event_queue.put({
                "type": "critic_warning", "step": step_num,
                "issues": verdict.issues, "suggestions": verdict.suggestions,
            })

        # HITL gate
        if verdict.triggers_hitl and settings.HITL_ENABLED:
            event_queue.put({
                "type": "hitl_gate", "step": step_num, "action": action,
                "amount": verdict.max_dollar_amount, "issues": verdict.issues,
                "message": f"High-stakes: ${verdict.max_dollar_amount:,.0f}. Review recommended.",
            })

        scratchpad.append({"type": "observation", "action": action, "result": result})
        summary = result.get("summary", "") if isinstance(result, dict) else str(result)[:300]
        event_queue.put({"type": "observation", "step": step_num, "action": action, "summary": summary})

        plan_step.status = "done" if verdict.passed else "failed"
        return result

    @staticmethod
    def _build_execution_waves(plan: ExecutionPlan) -> list[list[PlanStep]]:
        """
        Organize plan steps into sequential waves.
        Steps with the same parallel_group run together in one wave.
        Steps with dependencies wait for their dependencies to complete.
        """
        # Separate SYNTHESIZE step
        execution_steps = [s for s in plan.steps if s.tool != "SYNTHESIZE"]

        if not execution_steps:
            return []

        # Group by parallel_group
        waves: list[list[PlanStep]] = []
        grouped: dict[int, list[PlanStep]] = {}
        ungrouped: list[PlanStep] = []

        for s in execution_steps:
            if s.parallel_group is not None:
                grouped.setdefault(s.parallel_group, []).append(s)
            else:
                ungrouped.append(s)

        # Add parallel groups as waves
        for pg in sorted(grouped.keys()):
            waves.append(grouped[pg])

        # Add ungrouped steps as individual waves
        for s in ungrouped:
            waves.append([s])

        return waves if waves else [[s] for s in execution_steps]


    # ── Private: Planning ─────────────────────────────────────────────────────

    def _plan(self, question: str, scratchpad: list[dict]) -> tuple[str, dict, dict]:
        """
        Call qwen3:8b with the question + current scratchpad to get the
        next THOUGHT and ACTION. Interrogates Ollama for token metrics.

        Returns:
            (thought_text, action_dict, metrics_dict)
        """
        scratchpad_text = ""
        for step in scratchpad:
            stype = step.get("type")
            if stype == "thought":
                scratchpad_text += f"\nTHOUGHT: {step['content']}"
            elif stype == "action":
                scratchpad_text += f"\nACTION: {json.dumps({'action': step.get('action'), 'action_input': step.get('action_input')})}"
            elif stype == "observation":
                result = step.get("result", {})
                summary = result.get("summary", str(result)[:400]) if isinstance(result, dict) else str(result)[:400]
                scratchpad_text += f"\nOBSERVATION: {summary}"
            elif stype == "error":
                scratchpad_text += f"\nERROR ({step.get('action', '?')}): {step.get('error', '')}"

        prompt = (
            f"QUESTION: {question}\n\n"
            f"SCRATCHPAD SO FAR:{scratchpad_text or ' (empty — this is the first step)'}\n\n"
            "What is your next THOUGHT and ACTION?"
        )

        import httpx
        metrics = {"input_tokens": 0, "output_tokens": 0, "latency_ms": 0}
        t0 = time.monotonic()
        
        try:
            with httpx.Client(timeout=self.llm.timeout) as client:
                response = client.post(
                    f"{self.llm.host}/api/chat",
                    json={
                        "model": self.llm.model,
                        "messages": [
                            {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                            {"role": "user", "content": prompt}
                        ],
                        "stream": False,
                    },
                )
                response.raise_for_status()
                data = response.json()
                raw = data.get("message", {}).get("content", "")
                
                metrics["input_tokens"]  = data.get("prompt_eval_count", 0)
                metrics["output_tokens"] = data.get("eval_count", 0)
                metrics["latency_ms"]    = int((time.monotonic() - t0) * 1000)
                
        except Exception as exc:
            logger.error(f"Planner API call failed: {exc}")
            raise

        # Strip <think> traces before parsing
        cleaned = _strip_think(raw)

        # Extract THOUGHT text (everything before the JSON block)
        thought = ""
        thought_match = re.search(r"THOUGHT:\s*(.*?)(?=```|\{)", cleaned, flags=re.DOTALL)
        if thought_match:
            thought = thought_match.group(1).strip()

        action_dict = _extract_action(cleaned)
        if action_dict is None:
            blame = cleaned[:800] if cleaned.strip() else raw[:800]
            if not blame.strip():
                blame = "[Model returned completely empty response]"
            raise ValueError(f"Could not parse ACTION from model output:\n{blame}")

        return thought, action_dict, metrics

    # ── Private: Tool dispatch ────────────────────────────────────────────────

    def _dispatch_tool(
        self,
        action: str,
        action_input: dict,
        step_num: int,
        event_queue: queue.Queue,
    ) -> dict:
        """Route action to the correct tool wrapper, enforcing per-tool timeout."""
        tool_map = {
            "run_sql":          self._run_sql,
            "run_forecast":     self._run_forecast,
            "run_simulation":   self._run_simulation,
            "lookup_external":  self._run_external_lookup,
        }
        fn = tool_map.get(action)
        if fn is None:
            err = f"Unknown action '{action}'. Valid actions: {list(tool_map.keys())}."
            logger.warning(err)
            return {"summary": err}

        executor = ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(fn, action_input)
        except RuntimeError as exc:
            # Server shutting down — cannot schedule new futures
            msg = f"Tool '{action}' aborted: server shutting down."
            logger.warning(msg)
            return {"summary": msg, "error": "shutdown"}

        try:
            return future.result(timeout=settings.AGENT_TOOL_TIMEOUT_SECONDS)
        except FuturesTimeout:
            msg = f"Tool '{action}' timed out after {settings.AGENT_TOOL_TIMEOUT_SECONDS}s."
            logger.warning(msg)
            return {"summary": msg, "error": "timeout"}
        except Exception as exc:
            msg = f"Tool '{action}' raised an error: {exc}"
            logger.error(msg)
            return {"summary": msg, "error": str(exc)}
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    # ── Private: Tool wrappers ────────────────────────────────────────────────

    def _run_sql(self, action_input: dict) -> dict:
        """
        Run the 13-node pipeline for a historical data question.

        The agent-level snapshot (written by _write_snapshot) captures the
        full scratchpad including all tool results, so we suppress the
        per-pipeline snapshot node to avoid:
          - Double-nesting of snapshot folders
          - Stray root-level snapshots from timed-out pipeline threads
        """
        question = action_input.get("question", "")
        if not question:
            return {"summary": "No question provided to run_sql."}

        state = self.pipeline.run(question, skip_snapshot=True)

        # Extract relevant fields for the scratchpad
        interpretation = state.get("interpretation") or {}
        report         = state.get("report") or {}
        query_result   = state.get("query_result") or {}

        # query_result["rows"] is the INTEGER row count.
        # query_result["data"] or ["preview"] is the actual LIST of row dicts.
        rows = query_result.get("data") or query_result.get("preview") or []
        if isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict):
                    for k, v in list(r.items()):
                        if hasattr(v, "isoformat"):
                            r[k] = v.isoformat()

        summary = (
            interpretation.get("summary")
            or report.get("executive_summary")
            or state.get("error")
            or "SQL pipeline returned no summary."
        )

        return {
            "summary":    summary,
            "data":       rows,
            "chart_code": state.get("chart_code"),
            "headline":   report.get("headline"),
            "error":      state.get("error"),
        }


    def _run_forecast(self, action_input: dict) -> dict:
        """Run Prophet to project a financial metric forward."""
        if not self.forecaster:
            return {"summary": "Prophet forecaster is not available on this server."}

        metric  = action_input.get("metric", "revenue")
        periods = int(action_input.get("periods", 6))
        question = action_input.get("question", f"Forecast {metric} for the next {periods} months")

        original_periods = getattr(self.forecaster, "periods", 6)
        self.forecaster.periods = periods
        try:
            result = self.forecaster.forecast(question=question, llm=self.llm, metric=metric)
        finally:
            self.forecaster.periods = original_periods

        # Convert forecast DataFrame to JSON-serialisable records
        forecast_df = result.get("forecast")
        rows = []
        if forecast_df is not None:
            try:
                rows = forecast_df[["ds", "yhat", "yhat_lower", "yhat_upper"]].to_dict(orient="records")
                # Ensure datetime is serialisable
                for r in rows:
                    for k, v in r.items():
                        if hasattr(v, "isoformat"):
                            r[k] = v.isoformat()
            except Exception:
                rows = []

        summary = result.get("summary") or f"Forecast for {metric} over {periods} months."
        return {
            "summary":    summary,
            "data":       rows,
            "chart_code": result.get("chart_code"),
            "metric":     metric,
            "periods":    periods,
        }

    def _run_simulation(self, action_input: dict) -> dict:
        """Run a MESA what-if simulation."""
        if not self.simulator:
            return {"summary": "MESA simulator is not available on this server."}

        scenario = action_input.get("scenario", {})
        months   = int(action_input.get("months", settings.MESA_DEFAULT_MONTHS))

        result = self.simulator.simulate(scenario=scenario, months=months)

        rows = []
        sim_data = result.get("monthly_results") or result.get("data") or []
        if isinstance(sim_data, list):
            rows = sim_data
        elif hasattr(sim_data, "to_dict"):
            rows = sim_data.to_dict(orient="records")

        summary = result.get("summary") or f"MESA simulation over {months} months."
        return {
            "summary":    summary,
            "data":       rows,
            "chart_code": result.get("chart_code"),
            "risk_flags": result.get("risk_flags", []),
        }

    def _run_external_lookup(self, action_input: dict) -> dict:
        """
        Look up supplementary context from Wikipedia/Wikidata.
        No API key required — uses open REST APIs.
        """
        try:
            result = lookup_external(action_input)
            return result
        except Exception as exc:
            logger.warning(f"External lookup failed: {exc}")
            return {
                "summary": f"External lookup failed: {str(exc)[:200]}",
                "error": str(exc),
            }

    # ── Private: Snapshot ─────────────────────────────────────────────────────

    @staticmethod
    def _question_slug(question: str, max_words: int = 6) -> str:
        """
        Derive a short filesystem-safe folder name from the question.
        Example: "What is our AR aging breakdown?" → "what-is-our-ar-aging"
        """
        import re as _re
        # Strip punctuation and split into words
        words = _re.sub(r"[^a-zA-Z0-9\s]", "", question.lower()).split()
        # Drop very short filler words to keep slug meaningful
        stop = {"a", "an", "the", "is", "are", "our", "and", "or", "in",
                "of", "for", "to", "by", "with", "do", "we", "i", "it"}
        meaningful = [w for w in words if w not in stop]
        slug_words = meaningful[:max_words] if meaningful else words[:max_words]
        slug = "-".join(slug_words) if slug_words else "agent-run"
        return slug[:64]  # filesystem-safe length cap

    def _write_snapshot(
        self,
        question: str,
        scratchpad: list[dict],
        report: dict,
        exit_reason: str,
    ) -> str:
        """
        Write the full agent run to a human-named subfolder:
          snapshots/{query_slug}/{snap_id}.json

        Enriches the snapshot with dynamic metadata:
          - query_category (sql / forecast / simulation / multi_hop)
          - tools_used breakdown with call counts and success rates
          - data_points_collected from successful tool observations
          - per-step timing breakdown

        Returns the snap_id.
        """
        base_dir = settings.SNAPSHOT_DIR
        slug = getattr(self, '_current_slug', None) or self._question_slug(question)
        snap_dir = os.path.join(base_dir, slug)
        os.makedirs(snap_dir, exist_ok=True)

        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        uid = uuid.uuid4().hex[:6]
        snap_id = f"{slug}__{ts}_{uid}"

        # ── Dynamic metadata extraction ───────────────────────────────
        tools_used: dict[str, dict] = {}
        data_points = 0
        total_latency_ms = 0
        step_timings = []

        for step in scratchpad:
            stype = step.get("type")

            if stype == "thought":
                metrics = step.get("metrics", {})
                lat = metrics.get("latency_ms", 0)
                total_latency_ms += lat
                step_timings.append({
                    "type": "thought",
                    "latency_ms": lat,
                    "input_tokens": metrics.get("input_tokens", 0),
                    "output_tokens": metrics.get("output_tokens", 0),
                })

            elif stype == "action":
                action = step.get("action", "")
                if action not in tools_used:
                    tools_used[action] = {"calls": 0, "successes": 0, "failures": 0, "timeouts": 0}
                tools_used[action]["calls"] += 1

            elif stype == "observation":
                action = step.get("action", "")
                result = step.get("result", {})
                if isinstance(result, dict):
                    if result.get("error") or "timed out" in result.get("summary", ""):
                        if action in tools_used:
                            if "timed out" in result.get("summary", ""):
                                tools_used[action]["timeouts"] += 1
                            else:
                                tools_used[action]["failures"] += 1
                    else:
                        if action in tools_used:
                            tools_used[action]["successes"] += 1
                        # Count actual data points returned
                        data = result.get("data", [])
                        if isinstance(data, list):
                            data_points += len(data)

        # Classify query type dynamically
        tool_names = set(tools_used.keys()) - {"FINAL_ANSWER"}
        if len(tool_names) > 1:
            query_category = "multi_hop"
        elif "run_simulation" in tool_names:
            query_category = "simulation"
        elif "run_forecast" in tool_names:
            query_category = "forecast"
        else:
            query_category = "sql"

        # Pipeline success rate
        total_calls = sum(t["calls"] for t in tools_used.values() if t != "FINAL_ANSWER")
        total_successes = sum(t["successes"] for t in tools_used.values())
        success_rate = round(total_successes / max(total_calls, 1), 2)

        payload = {
            "snap_id":        snap_id,
            "query_slug":     slug,
            "query_category": query_category,
            "type":           "agent_run",
            "timestamp":      datetime.utcnow().isoformat(),
            "question":       question,
            "exit_reason":    exit_reason,

            # Dynamic execution metadata
            "execution_metadata": {
                "total_steps":         len(scratchpad),
                "total_latency_ms":    total_latency_ms,
                "data_points_collected": data_points,
                "pipeline_success_rate": success_rate,
                "tools_used":          tools_used,
                "step_timings":        step_timings,
            },

            "scratchpad":  scratchpad,
            "report":      report,
        }

        snap_path = os.path.join(snap_dir, f"{snap_id}.json")
        try:
            with open(snap_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, default=str)
            logger.info(f"Agent snapshot written: {snap_path}")
        except Exception as exc:
            logger.error(f"Failed to write agent snapshot: {exc}")

        # ── Write human-readable SUMMARY.md ─────────────────────────
        try:
            tools_summary = "\n".join(
                f"  - **{name}**: {info['calls']} calls, "
                f"{info['successes']} success, {info['failures']} fail, "
                f"{info['timeouts']} timeout"
                for name, info in tools_used.items()
                if name != "FINAL_ANSWER"
            ) or "  - (none)"

            findings = report.get("key_findings", [])
            findings_md = "\n".join(f"  - {f}" for f in findings) or "  - (none)"

            recs = report.get("recommendations", [])
            recs_md = "\n".join(f"  - {r}" for r in recs) or "  - (none)"

            summary_md = (
                f"# {report.get('headline', 'Agent Run Summary')}\n\n"
                f"**Question:** {question}\n\n"
                f"**Category:** `{query_category}` | "
                f"**Exit:** `{exit_reason}` | "
                f"**Partial:** `{report.get('partial', False)}`\n\n"
                f"**Snap ID:** `{snap_id}`\n\n"
                f"---\n\n"
                f"## Execution Metrics\n\n"
                f"| Metric | Value |\n"
                f"|--------|-------|\n"
                f"| Total Steps | {len(scratchpad)} |\n"
                f"| Total LLM Latency | {total_latency_ms:,}ms |\n"
                f"| Data Points Collected | {data_points} |\n"
                f"| Pipeline Success Rate | {success_rate:.0%} |\n\n"
                f"## Tools Used\n\n{tools_summary}\n\n"
                f"## Executive Summary\n\n"
                f"{report.get('executive_summary', '(none)')}\n\n"
                f"## Key Findings\n\n{findings_md}\n\n"
                f"## Recommendations\n\n{recs_md}\n"
            )

            summary_path = os.path.join(snap_dir, "SUMMARY.md")
            with open(summary_path, "w", encoding="utf-8") as f:
                f.write(summary_md)
        except Exception as exc:
            logger.warning(f"Failed to write SUMMARY.md: {exc}")

        return snap_id


