"""
Agent Synthesizer
=================
Transforms the accumulated ReAct scratchpad into a single, unified BI report.

Key responsibilities:
  - Reads all tool observations from the scratchpad.
  - Calls qwen3:8b once to synthesize a structured BI payload.
  - Fuses chart_code segments via AST-sandboxed exec().
  - Signals partial=True if the scratchpad is incomplete.
"""

import ast
import json
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ── AST Sandbox ────────────────────────────────────────────────────────────────
# Attributes that could escape the restricted exec() environment via dunders.
_DENIED_ATTRS = {
    "__class__", "__globals__", "__import__", "__builtins__",
    "mro", "__subclasses__", "__base__", "__bases__",
    "__dict__", "__code__", "__func__", "__closure__",
}


def _safe_exec_chart(code: str, data: Optional[list] = None) -> Optional[Any]:
    """
    Execute LLM-generated Plotly chart code inside a hardened sandbox.

    Protection layers:
      1. ast.parse() — rejects syntactically invalid code immediately.
      2. AST walk — rejects any Import, ImportFrom, and dunder Attribute nodes.
      3. exec() with restricted builtins — keeps only safe Python builtins.

    Pre-processing:
      - Fixes common LLM Plotly mistakes (e.g. format → tickformat).

    Returns the `fig` object if successful, or None on any error.
    """
    try:
        import plotly.graph_objects as go
        import plotly.express as px
        from plotly.subplots import make_subplots
        import pandas as pd

        # ── Sanitize common LLM Plotly mistakes ──────────────────────
        # The LLM frequently uses `format=` instead of `tickformat=`
        # on axis config dicts. Fix before parsing.
        sanitized_code = code
        # Replace `format=` inside axis/layout context with `tickformat=`
        sanitized_code = re.sub(
            r'\bformat\s*=\s*(["\'])',
            r'tickformat=\1',
            sanitized_code,
        )

        tree = ast.parse(sanitized_code)

        class SandboxTransformer(ast.NodeTransformer):
            def visit_Import(self, node):
                # Remove import statements entirely since we inject the scope
                return None
            def visit_ImportFrom(self, node):
                return None
            def visit_Attribute(self, node):
                if node.attr in _DENIED_ATTRS:
                    raise ValueError(f"Disallowed attribute access in chart code: {node.attr}")
                return self.generic_visit(node)

        tree = SandboxTransformer().visit(tree)
        ast.fix_missing_locations(tree)

        df = pd.DataFrame(data or [])

        # Safe subset of Python builtins — the LLM frequently uses
        # dict(), list(), range(), len(), etc. in chart code.
        _SAFE_BUILTINS = {
            "dict": dict, "list": list, "tuple": tuple, "set": set,
            "int": int, "float": float, "str": str, "bool": bool,
            "range": range, "len": len, "min": min, "max": max,
            "sum": sum, "round": round, "abs": abs,
            "enumerate": enumerate, "zip": zip, "sorted": sorted,
            "reversed": reversed, "map": map, "filter": filter,
            "True": True, "False": False, "None": None,
            "print": lambda *a, **kw: None,  # swallow prints
        }

        local_scope: dict = {
            "go": go,
            "px": px,
            "make_subplots": make_subplots,
            "pd": pd,
            "df": df,
        }

        exec(compile(tree, "<chart>", "exec"), {"__builtins__": _SAFE_BUILTINS}, local_scope)
        return local_scope.get("fig")

    except Exception as exc:
        logger.warning(f"Chart exec failed: {exc}")
        return None


# ── Synthesis Prompt ───────────────────────────────────────────────────────────
_SYNTHESIS_SYSTEM = """You are a senior financial analyst. You will be given a multi-tool research scratchpad and you must produce a unified, executive-grade BI report.

/no_think

The report must be a valid JSON object with exactly these fields:
{
  "headline": "A single punchy headline (max 15 words)",
  "executive_summary": "2-3 sentences connecting all findings holistically.",
  "key_findings": [
    "One finding per tool result, with specific numbers from the data."
  ],
  "recommendations": [
    "3-5 concrete, actionable recommendations based on the findings."
  ],
  "sources": ["list of tool names called, in order"]
}

Rules:
- Include specific numbers, percentages, and department/metric names from the scratchpad.
- Explicitly connect multiple tool results (e.g., compare the SQL historical result with the Prophet forecast).
- Do not invent data not present in the scratchpad.
- Output ONLY the raw JSON object. No preamble, no explanation, no markdown fences, no <think> blocks.
- You MUST begin your response with the opening brace { of the JSON object.
"""


class Synthesizer:
    """
    Produces a unified BI report from the accumulated agent scratchpad.

    Args:
        llm: An initialized OllamaLLM instance.
    """

    def __init__(self, llm) -> None:
        self.llm = llm

    def synthesize(
        self,
        question: str,
        scratchpad: list[dict],
        partial: bool = False,
    ) -> dict:
        """
        Build a unified BI payload from the scratchpad.

        Args:
            question:   The original user question.
            scratchpad: List of step dicts from the orchestrator.
            partial:    True if the loop exited before FINAL_ANSWER.

        Returns:
            A dict with keys: headline, executive_summary, key_findings,
            recommendations, sources, combined_chart_code, partial.
        """
        # ── Collect sources and chart data from scratchpad ────────────
        sources: list[str] = []
        chart_data_pairs: list[tuple[str, list[dict]]] = []

        for step in scratchpad:
            if step.get("type") == "observation":
                action = step.get("action", "")
                if action and action not in sources:
                    sources.append(action)
                result = step.get("result", {})
                if isinstance(result, dict):
                    if result.get("chart_code"):
                        chart_data = result.get("data", [])
                        chart_data_pairs.append((result["chart_code"], chart_data))

        # ── Compact scratchpad text for LLM synthesis prompt ──────────
        scratchpad_text = self._format_scratchpad(scratchpad)

        prompt = (
            f"ORIGINAL QUESTION:\n{question}\n\n"
            f"RESEARCH SCRATCHPAD:\n{scratchpad_text}\n\n"
            "Produce the unified BI report JSON now."
        )

        # ── LLM synthesis call (with retry on empty response) ─────────
        raw = ""
        try:
            raw = self.llm.generate(
                prompt=prompt,
                system=_SYNTHESIS_SYSTEM,
                temperature=0.2,
                max_tokens=2048,
            )
            # Retry once if the LLM returned an empty response (common
            # after heavy parallel execution due to GPU memory pressure).
            if not raw.strip():
                logger.warning("Synthesizer got empty response, retrying once...")
                raw = self.llm.generate(
                    prompt=prompt,
                    system=_SYNTHESIS_SYSTEM,
                    temperature=0.3,
                    max_tokens=3072,
                )
            report = self._parse_json(raw, scratchpad=scratchpad)
        except Exception as exc:
            logger.error(f"Synthesis LLM call failed: {exc}")
            report = {
                "headline": "BI Report (synthesis error)",
                "executive_summary": f"The synthesizer encountered an error: {exc}",
                "key_findings": [],
                "recommendations": [],
            }

        # Ensure sources from scratchpad override/supplement LLM output
        report["sources"] = sources or report.get("sources", [])
        report["partial"] = partial

        # ── Chart code fusion ──────────────────────────────────────────
        combined_chart_code = None
        if chart_data_pairs:
            combined_chart_code = self._fuse_charts(chart_data_pairs)
        report["combined_chart_code"] = combined_chart_code

        return report

    # ── Private helpers ────────────────────────────────────────────────────────

    def _format_scratchpad(self, scratchpad: list[dict]) -> str:
        """Render the scratchpad as a readable text block for the LLM."""
        lines = []
        for i, step in enumerate(scratchpad, 1):
            stype = step.get("type", "unknown")
            if stype == "thought":
                lines.append(f"[Step {i}] THOUGHT: {step.get('content', '')}")
            elif stype == "action":
                action = step.get("action", "")
                action_input = step.get("action_input", {})
                lines.append(f"[Step {i}] ACTION: {action}({json.dumps(action_input)})")
            elif stype == "observation":
                result = step.get("result", {})
                summary = result.get("summary", str(result)[:500]) if isinstance(result, dict) else str(result)[:500]
                lines.append(f"[Step {i}] OBSERVATION from {step.get('action', '?')}: {summary}")
            elif stype == "error":
                lines.append(f"[Step {i}] ERROR from {step.get('action', '?')}: {step.get('error', '')}")
        return "\n".join(lines)

    def _fuse_charts(self, chart_data_pairs: list[tuple[str, list[dict]]]) -> Optional[str]:
        """
        Fuse multiple chart_code strings into a single multi-panel Plotly figure.
        Returns a Python code string representing the combined fig, or None on failure.
        """
        try:
            from plotly.subplots import make_subplots
            import plotly.graph_objects as go

            # Execute each chart individually and collect subfigure traces
            figs = []
            for code, data in chart_data_pairs:
                fig = _safe_exec_chart(code, data)
                if fig is not None:
                    figs.append(fig)

            if not figs:
                return None

            if len(figs) == 1:
                return chart_data_pairs[0][0]  # Return original code if only one chart

            # Build a combined multi-panel code string
            n = len(figs)
            rows = (n + 1) // 2
            cols = min(n, 2)
            combined_code_lines = [
                "from plotly.subplots import make_subplots",
                "import plotly.graph_objects as go",
                f"fig = make_subplots(rows={rows}, cols={cols})",
            ]
            for idx, subfig in enumerate(figs):
                row = (idx // 2) + 1
                col = (idx % 2) + 1
                for trace in subfig.data:
                    trace_type = type(trace).__name__
                    combined_code_lines.append(
                        f"fig.add_trace(go.{trace_type}(name='{trace.name or ''}'), row={row}, col={col})"
                    )
            combined_code_lines.append("fig.show()")
            return "\n".join(combined_code_lines)

        except Exception as exc:
            logger.warning(f"Chart fusion failed: {exc}")
            return None

    def _parse_json(self, raw: str, scratchpad: list[dict] = None) -> dict:
        """
        Robustly extract a JSON object from the LLM response.
        Strips <think> blocks and markdown fences before parsing.
        Handles JSONL (one object per line) and truncated JSON.
        Falls back to scratchpad-based report construction.
        """
        # Strip <think> blocks (qwen3:8b reasoning traces)
        text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()

        # Strip markdown code fences if present
        text = re.sub(r"^```(?:json)?\s*", "", text).strip()
        text = re.sub(r"\s*```$", "", text).strip()

        # ── Attempt 1: Direct parse ──────────────────────────────────
        # First try the full text as-is (ideal case: single JSON object)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # ── Attempt 2: JSONL merge ───────────────────────────────────
        # qwen3 sometimes emits each field as a separate JSON object
        # per line:  {"headline": "..."}\n{"executive_summary": "..."}\n...
        # Detect and merge them.
        lines = [l.strip() for l in text.splitlines() if l.strip().startswith("{")]
        if len(lines) > 1:
            merged = {}
            for line in lines:
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        merged.update(obj)
                except json.JSONDecodeError:
                    # This line is truncated — try to repair it
                    repaired_line = self._repair_truncated_json(line)
                    if repaired_line:
                        try:
                            obj = json.loads(repaired_line)
                            if isinstance(obj, dict):
                                merged.update(obj)
                        except json.JSONDecodeError:
                            pass
            if merged:
                logger.info(f"Synthesizer merged {len(lines)} JSONL lines into single report")
                return merged

        # ── Attempt 3: Extract first { ... } block ───────────────────
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match:
            block = match.group(0)
            try:
                return json.loads(block)
            except json.JSONDecodeError as exc:
                logger.warning(f"Synthesizer JSON parse failed: {exc}\nRaw: {raw[:500]}")

                # ── Attempt 4: Truncation repair ─────────────────────
                repaired = self._repair_truncated_json(block)
                if repaired:
                    try:
                        parsed = json.loads(repaired)
                        logger.info("Synthesizer JSON repaired from truncated output")
                        return parsed
                    except json.JSONDecodeError:
                        pass
        else:
            logger.warning(f"Synthesizer: no JSON object found in response\nRaw: {raw[:500]}")

        # Auto-build a report from scratchpad observations instead of
        # returning a useless placeholder.
        return self._fallback_report(scratchpad)

    @staticmethod
    def _repair_truncated_json(text: str) -> str | None:
        """
        Close unclosed brackets/braces in truncated JSON.

        Handles the common patterns:
          {"key_findings": ["a", "b", "c   →  {"key_findings": ["a", "b"]}
          {"headline": "x", "key_findings  →  {"headline": "x"}
        """
        if not text or not text.strip().startswith('{'):
            return None

        # Find the last position that ends a valid value
        # (after a complete string, number, true, false, null, ], or })
        # and truncate there, then close all open brackets.
        
        # Strategy: walk the string counting brackets, find last valid json value end
        cleaned = text.rstrip()

        # Remove any trailing incomplete string (text after the last complete quote pair)
        # Find position of last complete key-value or array element
        last_good = -1
        in_string = False
        escape = False
        bracket_stack = []

        for i, ch in enumerate(cleaned):
            if escape:
                escape = False
                continue
            if ch == '\\':
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                if not in_string:
                    last_good = i  # end of a complete string
                continue
            if in_string:
                continue
            if ch in '{[':
                bracket_stack.append(ch)
            elif ch in '}]':
                if bracket_stack:
                    bracket_stack.pop()
                last_good = i
            elif ch == ',':
                last_good = i - 1  # before the comma

        if last_good < 0:
            return None

        # Truncate at last good position + 1
        result = cleaned[:last_good + 1].rstrip(',')

        # Recount open brackets in the truncated text
        in_string = False
        escape = False
        stack = []
        for ch in result:
            if escape:
                escape = False
                continue
            if ch == '\\':
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch in '{[':
                stack.append(ch)
            elif ch in '}]':
                if stack:
                    stack.pop()

        # Close all unclosed brackets in reverse order
        for opener in reversed(stack):
            result += ']' if opener == '[' else '}'

        return result if result.strip().startswith('{') else None

    def _fallback_report(self, scratchpad: list[dict] = None) -> dict:
        """
        Build a meaningful report directly from scratchpad observations
        when the LLM synthesis call returns empty/unparseable content.
        """
        findings = []
        headlines = []
        summaries = []

        for step in (scratchpad or []):
            if step.get("type") != "observation":
                continue
            result = step.get("result", {})
            if not isinstance(result, dict):
                continue
            # Collect headlines and summaries from tool outputs
            if result.get("headline"):
                headlines.append(result["headline"])
            if result.get("summary") and not result.get("error"):
                summaries.append(result["summary"])
                findings.append(result["summary"][:200])

        headline = headlines[0] if headlines else "Financial Analysis Report"
        summary = " ".join(summaries[:3]) if summaries else (
            "Synthesis was auto-generated from tool observations "
            "because the LLM returned an empty response."
        )

        return {
            "headline": headline,
            "executive_summary": summary[:500],
            "key_findings": findings[:5],
            "recommendations": [
                "Review the detailed tool observations in the snapshot for complete data.",
                "Re-run the query if the report appears incomplete.",
            ],
        }
