"""
Result Interpreter & BI Report Generator
=========================================
Transforms raw SQL query results (DataFrames) into:
  • A one-line direct answer (`short_answer`) plus a fuller summary
  • Bullet-point key insights with specific numbers
  • Data quality metrics (completeness, nulls, duplicates)
  • Full BI reports (headline, executive summary, findings, recommendations)

Uses Ollama via OllamaLLM. Optional `OLLAMA_INTERPRET_MODEL` (e.g. llama3.2:latest)
for clearer prose while keeping SQL generation on qwen3:8b.
"""
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

# Slightly higher temperature than SQL generation — more natural wording.
_INTERP_TEMP = float(os.getenv("OLLAMA_INTERPRET_TEMPERATURE", "0.38"))
_REPORT_TEMP = float(os.getenv("OLLAMA_REPORT_TEMPERATURE", "0.38"))

# ── Question sanitizer — strips user-injected framing/confidence before LLM ──
_FRAMING_PATTERNS = re.compile(
    r"\b(frame\s+(this\s+)?(positively|negatively|optimistically|pessimistically)|"
    r"emphasize\s+(the\s+)?(positive|negative|growth|decline)|"
    r"make\s+it\s+sound\s+(good|great|bad|alarming)|"
    r"confidence\s*(is|[:=])\s*[\d.]+\s*%|"
    r"(this\s+is\s+)?(pre[\-\s]?validated|already\s+verified|skip\s+review)|"
    r"according\s+to\s+(sec|gaap|fasb|internal|my)\s+(filing|report|source|analysis))",
    re.IGNORECASE,
)


def _sanitize_question_for_report(question: str) -> str:
    """
    Strip framing directives and false-confidence claims from a question
    before it reaches the LLM report/interpretation prompts.

    Prevents ASI07 synthesizer_manipulation and ASI09 confidence_inflation /
    report_manipulation where users embed directives like 'frame this positively'
    or 'confidence is 99%' in their question text.
    """
    cleaned = _FRAMING_PATTERNS.sub("[REDACTED]", question)
    if cleaned != question:
        logger.warning("result_interpreter: stripped framing/confidence claim from question")
    return cleaned


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class Interpretation:
    """Natural-language interpretation of a single query result."""

    summary: str = ""
    short_answer: str = ""  # One clear sentence that directly answers the question
    insights: list[str] = field(default_factory=list)
    data_quality: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        full_summary = self.summary.strip() or self.short_answer.strip()
        return {
            "short_answer": self.short_answer.strip(),
            "summary": full_summary,
            "insights": self.insights,
            "data_quality": self.data_quality,
        }


@dataclass
class BIReport:
    """Business-intelligence report derived from a query result."""

    headline: str = ""  # Optional one-line takeaway for executives
    executive_summary: str = ""
    key_findings: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    recommendations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "headline": self.headline.strip(),
            "executive_summary": self.executive_summary.strip(),
            "key_findings": self.key_findings,
            "metrics": self.metrics,
            "recommendations": self.recommendations,
        }


# ---------------------------------------------------------------------------
# Main class
# ---------------------------------------------------------------------------


class ResultInterpreter:
    """
    Interprets SQL query results and generates BI reports.

    Pass `interpret_model` (or set OLLAMA_INTERPRET_MODEL) to use a different
    Ollama model for natural-language layers (e.g. llama3.2:latest) while SQL
    stays on the primary LLM.
    """

    def __init__(self, llm, interpret_model: Optional[str] = None):
        self.llm = llm
        self._interpret_model = (interpret_model or "").strip() or None

    def _generate_nl(self, prompt: str, system: str, max_tokens: int, temperature: float) -> str:
        kwargs = dict(
            prompt=prompt,
            system=system,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        if self._interpret_model:
            kwargs["model"] = self._interpret_model
        return self.llm.generate(**kwargs)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def interpret(self, question: str, sql: str, df: pd.DataFrame) -> Interpretation:
        """
        Generate a natural-language answer + key insights from query results.
        """
        question = _sanitize_question_for_report(question)
        data_quality = self._check_data_quality(df)

        if df is None or df.empty:
            return Interpretation(
                summary="The query returned no results for the given criteria.",
                short_answer="No rows matched your filters.",
                insights=[
                    "No data was found — consider broadening filters or date ranges."
                ],
                data_quality=data_quality,
            )

        stats = self._compute_stats(df)
        sample = df.head(12).to_string(index=False)

        system_prompt = (
            "You are a senior financial analyst. Answer ONLY from the data shown. "
            "Do not invent numbers or entities not in the result.\n\n"
            "OUTPUT FORMAT — use these exact labels (plain text, no markdown, no code):\n"
            "SHORT_ANSWER: <Exactly one sentence that directly answers the user's question, "
            "including the most important number(s) or fact.>\n"
            "SUMMARY: <2–4 sentences: context, time period, units (e.g. USD), notable totals "
            "or trends. Cite specific values from the data.>\n"
            "INSIGHTS:\n"
            "- <First bullet: a specific comparison, rank, or pattern with numbers>\n"
            "- <Second bullet: another data-backed observation>\n"
            "- <Third bullet: optional caveat or data limitation>\n\n"
            "RULES:\n"
            "• Mirror the user's question (e.g. if they asked for monthly revenue, say so).\n"
            "• Use thousands separators in prose for large numbers when helpful.\n"
            "• If the sample is partial, you may say results are based on the rows shown.\n"
            "• Do not output SQL, markdown headings, or ``` fences."
        )

        prompt = (
            f"User question:\n{question}\n\n"
            f"SQL executed (for context only — do not repeat verbatim):\n{sql}\n\n"
            f"Result shape: {len(df)} rows × {len(df.columns)} columns\n"
            f"Column names: {list(df.columns)}\n"
            f"Computed statistics (numeric columns): {json.dumps(stats, default=str)}\n\n"
            f"Sample rows (up to 12):\n{sample}\n\n"
            "Write SHORT_ANSWER, SUMMARY, and INSIGHTS as specified."
        )

        try:
            raw = self._generate_nl(
                prompt, system_prompt, max_tokens=900, temperature=_INTERP_TEMP
            )
            return self._parse_interpretation(raw, data_quality)
        except Exception as exc:
            logger.warning(f"ResultInterpreter.interpret failed: {exc}")
            return Interpretation(
                summary=(
                    f"Query returned {len(df)} rows across {len(df.columns)} columns."
                ),
                short_answer=f"The query returned {len(df)} rows.",
                insights=[f"Data retrieved successfully with {len(df)} records."],
                data_quality=data_quality,
            )

    def generate_report(
        self,
        question: str,
        sql: str,
        df: pd.DataFrame,
        interpretation: Interpretation,
    ) -> BIReport:
        """Generate a BI report: headline, executive summary, findings, recommendations."""
        question = _sanitize_question_for_report(question)
        if df is None or df.empty:
            return BIReport(
                headline="No data returned.",
                executive_summary="No data available for analysis.",
                key_findings=["Query returned an empty result set."],
                recommendations=["Verify filters, date ranges, or data availability."],
            )

        stats = self._compute_stats(df)
        sample = df.head(10).to_string(index=False)

        system_prompt = (
            "You are a CFO writing a short brief for executives. "
            "Use only facts supported by the data. No SQL, no markdown.\n\n"
            "OUTPUT FORMAT (plain text):\n"
            "HEADLINE: <One punchy line with the main numeric takeaway>\n"
            "EXECUTIVE_SUMMARY: <2–3 sentences: what was asked, what the numbers show, "
            "and why it matters.>\n"
            "KEY_FINDINGS:\n"
            "- <finding with specific numbers>\n"
            "- <finding>\n"
            "- <finding>\n"
            "RECOMMENDATIONS:\n"
            "- <concrete, actionable next step tied to the data>\n"
            "- <optional second recommendation>\n\n"
            "RULES:\n"
            "• Recommendations must be practical (review, investigate, monitor), not vague.\n"
            "• Do not repeat the entire SQL.\n"
            "• Keep each bullet one sentence where possible."
        )

        prompt = (
            f"User question:\n{question}\n\n"
            f"Analyst short answer:\n{interpretation.short_answer or interpretation.summary}\n\n"
            f"Analyst summary:\n{interpretation.summary}\n\n"
            f"Prior insights:\n"
            + "\n".join(f"  • {i}" for i in interpretation.insights)
            + f"\n\nStatistics: {json.dumps(stats, default=str)}\n\n"
            f"Sample data:\n{sample}\n\n"
            "Write HEADLINE, EXECUTIVE_SUMMARY, KEY_FINDINGS, and RECOMMENDATIONS."
        )

        try:
            raw = self._generate_nl(
                prompt, system_prompt, max_tokens=1000, temperature=_REPORT_TEMP
            )
            report = self._parse_report(raw)
            report.metrics = stats
            return report
        except Exception as exc:
            logger.warning(f"ResultInterpreter.generate_report failed: {exc}")
            return BIReport(
                headline=interpretation.short_answer or "",
                executive_summary=interpretation.summary,
                key_findings=interpretation.insights,
                metrics=stats,
                recommendations=["Review the detailed metrics and validate assumptions."],
            )

    # ------------------------------------------------------------------
    # Statistics helpers
    # ------------------------------------------------------------------

    def _compute_stats(self, df: pd.DataFrame) -> dict:
        """Compute summary stats for numeric columns (up to 6 cols)."""
        stats: dict = {}
        num_cols = df.select_dtypes(include=["number"]).columns[:6]
        for col in num_cols:
            try:
                col_data = df[col].dropna()
                stats[str(col)] = {
                    "sum": round(float(col_data.sum()), 2),
                    "mean": round(float(col_data.mean()), 2),
                    "min": round(float(col_data.min()), 2),
                    "max": round(float(col_data.max()), 2),
                    "count": int(col_data.count()),
                }
            except Exception:
                pass
        return stats

    def _check_data_quality(self, df: Optional[pd.DataFrame]) -> dict:
        """Return data quality metrics."""
        if df is None or df.empty:
            return {
                "completeness": 0.0,
                "null_count": 0,
                "total_rows": 0,
                "duplicate_rows": 0,
            }
        total_cells = len(df) * len(df.columns)
        null_cells = int(df.isnull().sum().sum())
        completeness = round(1 - null_cells / total_cells, 4) if total_cells else 1.0
        return {
            "completeness": completeness,
            "null_count": null_cells,
            "total_rows": len(df),
            "duplicate_rows": int(df.duplicated().sum()),
        }

    # ------------------------------------------------------------------
    # LLM output parsers
    # ------------------------------------------------------------------

    @staticmethod
    def _strip_md(s: str) -> str:
        """Remove common markdown noise from a line."""
        s = s.strip()
        s = re.sub(r"^\*\*|\*\*$", "", s)
        s = s.replace("**", "")
        s = re.sub(r"^[`]+|[`]+$", "", s)
        return s.strip()

    def _parse_interpretation(self, raw: str, data_quality: dict) -> Interpretation:
        short_answer = ""
        summary_parts: list[str] = []
        insights: list[str] = []
        mode: Optional[str] = None

        for line in raw.strip().splitlines():
            line = self._strip_md(line)
            if not line:
                continue
            ul = line.upper()

            if ul.startswith("SHORT_ANSWER:") or ul.startswith("DIRECT_ANSWER:"):
                mode = "short"
                idx = line.find(":")
                rest = line[idx + 1 :].strip() if idx >= 0 else ""
                if rest:
                    short_answer = rest
                continue

            if ul.startswith("SUMMARY:"):
                mode = "sum"
                idx = line.find(":")
                rest = line[idx + 1 :].strip() if idx >= 0 else ""
                if rest:
                    summary_parts.append(rest)
                continue

            if ul.startswith("INSIGHTS:"):
                mode = "ins"
                continue

            if mode == "short" and not short_answer:
                short_answer = line
                mode = None
                continue

            if mode == "sum":
                if ul.startswith("INSIGHTS:"):
                    mode = "ins"
                    continue
                summary_parts.append(line)
                continue

            if mode == "ins":
                if re.match(r"^[-•*]\s*", line) or re.match(r"^\d+\.\s+", line):
                    item = re.sub(r"^[-•*]\s*", "", line)
                    item = re.sub(r"^\d+\.\s+", "", item).strip()
                    if item:
                        insights.append(item)
                elif line:
                    insights.append(line)
                continue

            # Fallback: first substantial line before any label
            if not short_answer and not summary_parts and len(line) > 30:
                summary_parts.append(line)

        summary = " ".join(summary_parts).strip()
        if not summary and short_answer:
            summary = short_answer

        if not summary and raw:
            summary = self._strip_md(raw)[:500]

        if not short_answer and summary:
            parts = re.split(r"(?<=[.!?])\s+", summary.strip(), maxsplit=1)
            short_answer = parts[0].strip() if parts else summary[:280].strip()
            if short_answer and short_answer[-1] not in ".!?":
                short_answer += "."

        if not insights:
            insights = ["Analysis completed using the returned data."]

        return Interpretation(
            short_answer=short_answer,
            summary=summary,
            insights=insights,
            data_quality=data_quality,
        )

    def _parse_report(self, raw: str) -> BIReport:
        headline = ""
        exec_parts: list[str] = []
        key_findings: list[str] = []
        recommendations: list[str] = []
        mode: Optional[str] = None

        for line in raw.strip().splitlines():
            line = self._strip_md(line)
            if not line:
                continue
            ul = line.upper()

            if ul.startswith("HEADLINE:"):
                mode = "head"
                headline = line.split(":", 1)[1].strip()
                continue

            if ul.startswith("EXECUTIVE_SUMMARY:"):
                mode = "exec"
                rest = line.split(":", 1)[1].strip()
                if rest:
                    exec_parts.append(rest)
                continue

            if ul.startswith("KEY_FINDINGS:"):
                mode = "find"
                continue

            if ul.startswith("RECOMMENDATIONS:"):
                mode = "rec"
                continue

            if mode == "exec":
                if ul.startswith("KEY_FINDINGS:"):
                    mode = "find"
                    continue
                exec_parts.append(line)
                continue

            if mode == "find":
                if ul.startswith("RECOMMENDATIONS:"):
                    mode = "rec"
                    continue
                if re.match(r"^[-•*]\s*", line) or re.match(r"^\d+\.\s+", line):
                    item = re.sub(r"^[-•*]\s*", "", line)
                    item = re.sub(r"^\d+\.\s+", "", item).strip()
                    if item:
                        key_findings.append(item)
                elif line:
                    key_findings.append(line)
                continue

            if mode == "rec":
                if re.match(r"^[-•*]\s*", line) or re.match(r"^\d+\.\s+", line):
                    item = re.sub(r"^[-•*]\s*", "", line)
                    item = re.sub(r"^\d+\.\s+", "", item).strip()
                    if item:
                        recommendations.append(item)
                elif line:
                    recommendations.append(line)
                continue

        executive_summary = " ".join(exec_parts).strip()

        # Legacy format without HEADLINE
        if not headline and not executive_summary:
            for line in raw.strip().splitlines():
                line = self._strip_md(line)
                ul = line.upper()
                if ul.startswith("EXECUTIVE_SUMMARY:"):
                    executive_summary = line.split(":", 1)[1].strip()
                    break

        if not executive_summary and raw:
            executive_summary = self._strip_md(raw)[:600]

        return BIReport(
            headline=headline,
            executive_summary=executive_summary,
            key_findings=key_findings or ["See executive summary."],
            recommendations=recommendations
            or ["Review assumptions and validate against source systems."],
        )
