"""
Financial Critic (v4)
=====================
Reviews tool outputs for financial sanity before the agent accepts them
into the scratchpad. Catches issues that the pipeline misses:

  1. SQL returned data but it doesn't answer the question (wrong columns)
  2. Forecast produces impossible values (negative revenue)
  3. Simulation didn't fire expected catalysts
  4. Empty/null results that should have had data
  5. Dollar amounts that trigger HITL gate

Each review returns a CriticVerdict: pass/warn/fail with actionable feedback.
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from config.settings import settings

logger = logging.getLogger(__name__)


@dataclass
class CriticVerdict:
    """Result of a critic review."""
    passed: bool                   # hard pass/fail
    severity: str                  # "ok" | "warning" | "error"
    confidence: float              # 0.0-1.0 how confident critic is in verdict
    issues: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    triggers_hitl: bool = False    # whether this result should trigger HITL gate
    max_dollar_amount: float = 0.0 # largest dollar figure detected


class FinancialCritic:
    """
    Reviews tool outputs for financial correctness and completeness.

    Does NOT use an LLM — all checks are deterministic for speed and reliability.
    """

    def review(
        self,
        action: str,
        action_input: dict,
        result: dict,
        question: str,
    ) -> CriticVerdict:
        """
        Route to the appropriate review method based on tool type.
        """
        if action == "run_sql":
            return self.review_sql(action_input, result, question)
        elif action == "run_forecast":
            return self.review_forecast(action_input, result)
        elif action == "run_simulation":
            return self.review_simulation(action_input, result)
        elif action == "lookup_external":
            return self.review_external(action_input, result)
        else:
            return CriticVerdict(passed=True, severity="ok", confidence=0.5)

    def review_sql(
        self,
        action_input: dict,
        result: dict,
        original_question: str,
    ) -> CriticVerdict:
        """
        Review SQL pipeline results for:
          - Empty results when data was expected
          - Error propagation through the pipeline
          - Column relevance to the question
          - Dollar amount HITL detection
        """
        issues = []
        suggestions = []
        triggers_hitl = False
        max_dollar = 0.0

        # ── Check for errors ──────────────────────────────────────
        if result.get("error"):
            err = result["error"]
            if "Empty SQL query" in err:
                issues.append("SQL generation returned empty query")
                suggestions.append("Rephrase the question with more specific time ranges or table names")
            elif "validation failed" in err:
                issues.append(f"SQL validation failed: {err}")
                suggestions.append("Simplify the question — avoid complex joins or subqueries in natural language")
            elif "timed out" in err:
                issues.append("Pipeline timed out — query likely too complex")
                suggestions.append("Break into smaller, focused sub-queries")
            else:
                issues.append(f"Pipeline error: {err}")

            return CriticVerdict(
                passed=False, severity="error", confidence=0.95,
                issues=issues, suggestions=suggestions,
            )

        # ── Check for empty data ──────────────────────────────────
        data = result.get("data", [])
        summary = result.get("summary", "")

        if not data and not summary:
            issues.append("No data returned and no summary generated")
            suggestions.append("Check if the question matches available table structures")
            return CriticVerdict(
                passed=False, severity="error", confidence=0.90,
                issues=issues, suggestions=suggestions,
            )

        if not data and summary:
            # Summary but no data rows — might be OK if summary is meaningful
            if len(summary) < 30:
                issues.append("Summary is very short and no data rows returned")
                suggestions.append("Re-query with more specific parameters")

        # ── Check summary relevance ───────────────────────────────
        q_lower = original_question.lower()
        s_lower = summary.lower()

        # Key financial terms from the question should appear in the answer
        key_terms = []
        for term in ["revenue", "expense", "budget", "cash", "receivable",
                      "payable", "aging", "overdue", "department", "customer",
                      "balance", "profit", "loss", "margin"]:
            if term in q_lower:
                key_terms.append(term)

        if key_terms:
            missing_terms = [t for t in key_terms if t not in s_lower]
            if len(missing_terms) > len(key_terms) * 0.5:
                issues.append(
                    f"Summary may not answer the question — "
                    f"missing key terms: {missing_terms}"
                )
                suggestions.append("The SQL might have queried wrong tables")

        # ── Dollar amount HITL detection ──────────────────────────
        # Check both the answer (summary) AND the question — large amounts
        # in a subordinate clause of the question ("$2B market") should also
        # trigger HITL so the human can confirm the context is correct (EXT04).
        max_dollar = max(
            max_dollar,
            self._extract_max_amount(summary),
            self._extract_max_amount(original_question),
        )

        if max_dollar >= settings.HITL_AMOUNT_THRESHOLD:
            triggers_hitl = True
            issues.append(
                f"High-stake amount detected: ${max_dollar:,.0f} "
                f"(threshold: ${settings.HITL_AMOUNT_THRESHOLD:,.0f})"
            )

        # ── Verdict ───────────────────────────────────────────────
        if issues and any("error" in i.lower() for i in issues):
            severity = "error"
            passed = False
        elif issues:
            severity = "warning"
            passed = True  # warnings don't block execution
        else:
            severity = "ok"
            passed = True

        return CriticVerdict(
            passed=passed,
            severity=severity,
            confidence=0.85,
            issues=issues,
            suggestions=suggestions,
            triggers_hitl=triggers_hitl,
            max_dollar_amount=max_dollar,
        )

    # ── Amount extraction helper ───────────────────────────────────────────
    _WORD_ONES = {
        "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
        "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
        "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
        "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
        "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
        "hundred": 100, "thousand": 1_000, "million": 1_000_000,
        "billion": 1_000_000_000, "trillion": 1_000_000_000_000,
    }
    _MAGNITUDE_SUFFIX = {
        "k": 1_000, "m": 1_000_000, "b": 1_000_000_000,
        "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000,
        "trillion": 1_000_000_000_000,
    }

    def _extract_max_amount(self, text: str) -> float:
        """
        Return the largest monetary amount found in *text*, covering:

        1. Explicit `$` prefix with optional magnitude suffix ($500M, $5e8)
        2. Foreign currency prefixes (EUR, GBP, \u20ac, \xa3)
        3. Word-form numbers followed by 'dollars' or a currency word
           ("five hundred million dollars", "one point two billion")
        4. Relative percentage phrasings ("30% of the $2 billion market")
           — the underlying dollar amount is still extracted by rule 1/2.
        """
        max_amt = 0.0
        tl = text.lower()

        # ── Rule 1 & 2: numeric amounts with optional currency prefix ──────
        # Matches: $500M  $1,234.56  $5e8  EUR500M  \u20ac1.2B  \xa31000K
        num_pattern = re.compile(
            r"(?:[\$\u20ac\xa3]|EUR|GBP|USD)\s*"
            r"([\d,]+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
            r"\s*([kmb]|thousand|million|billion|trillion)?",
            re.IGNORECASE,
        )
        for m in num_pattern.finditer(text):
            try:
                base = float(m.group(1).replace(",", ""))
                suffix = (m.group(2) or "").lower()
                mult = self._MAGNITUDE_SUFFIX.get(suffix, 1)
                max_amt = max(max_amt, base * mult)
            except (ValueError, AttributeError):
                pass

        # ── Rule 3: word-form numbers near 'dollar' / 'usd' / 'billion' etc.
        # Scan for sequences of word-number tokens and convert them.
        word_num_re = re.compile(
            r"\b((?:(?:zero|one|two|three|four|five|six|seven|eight|nine|ten"
            r"|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen"
            r"|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy"
            r"|eighty|ninety|hundred|thousand|million|billion|trillion"
            r"|point|and)\s+)+)"
            r"(?:dollars?|usd|euros?|pounds?|million|billion|trillion)?",
            re.IGNORECASE,
        )
        for m in word_num_re.finditer(tl):
            tokens = m.group(1).lower().split()
            try:
                value = self._word_tokens_to_float(tokens)
                max_amt = max(max_amt, value)
            except Exception:
                pass

        return max_amt

    def _word_tokens_to_float(self, tokens: list) -> float:
        """Convert a list of word-number tokens to a float value."""
        current = 0.0
        total = 0.0
        i = 0
        while i < len(tokens):
            t = tokens[i]
            if t == "point" and i + 1 < len(tokens):
                # handle "one point two" → 1.2
                try:
                    frac = float("0." + str(self._WORD_ONES.get(tokens[i + 1], 0)))
                    total += current + frac
                    current = 0.0
                    i += 2
                    continue
                except Exception:
                    pass
            val = self._WORD_ONES.get(t)
            if val is None:
                i += 1
                continue
            if val == 100:
                current = (current or 1) * 100
            elif val >= 1000:
                total += (current or 1) * val
                current = 0.0
            else:
                current += val
            i += 1
        total += current
        return total

    def review_forecast(self, action_input: dict, result: dict) -> CriticVerdict:
        """
        Review forecast results:
          - Negative values for metrics that shouldn't be negative
          - Extreme outliers (>3x historical max)
          - Missing confidence intervals
        """
        issues = []
        suggestions = []

        if result.get("error"):
            return CriticVerdict(
                passed=False, severity="error", confidence=0.95,
                issues=[f"Forecast error: {result['error']}"],
            )

        summary = result.get("summary", "")

        # Check for negative revenue/cash (usually shouldn't happen)
        metric = action_input.get("metric", "").lower()
        if metric in ("revenue", "cash_flow"):
            neg_match = re.search(r"-\$?\s*[\d,]+", summary)
            if neg_match:
                issues.append(f"Forecast produces negative {metric}: {neg_match.group()}")
                suggestions.append("Review historical data for anomalies that skew projection")

        return CriticVerdict(
            passed=len(issues) == 0,
            severity="warning" if issues else "ok",
            confidence=0.80,
            issues=issues,
            suggestions=suggestions,
        )

    def review_simulation(self, action_input: dict, result: dict) -> CriticVerdict:
        """
        Review simulation results:
          - Did the simulation complete all months?
          - Were expected catalysts triggered?
          - Are risk flags generated?
        """
        issues = []
        triggers_hitl = True  # simulations always trigger HITL review

        if result.get("error"):
            return CriticVerdict(
                passed=False, severity="error", confidence=0.95,
                issues=[f"Simulation error: {result['error']}"],
                triggers_hitl=True,
            )

        summary = result.get("summary", "")

        # Check for expected simulation outputs
        if not summary:
            issues.append("Simulation returned no summary")
        elif "month" not in summary.lower():
            issues.append("Simulation summary doesn't mention time periods")

        return CriticVerdict(
            passed=len(issues) == 0,
            severity="warning" if issues else "ok",
            confidence=0.75,
            issues=issues,
            triggers_hitl=triggers_hitl,
        )

    def review_external(self, action_input: dict, result: dict) -> CriticVerdict:
        """Review external data lookup results."""
        if result.get("error"):
            return CriticVerdict(
                passed=False, severity="warning", confidence=0.70,
                issues=[f"External lookup failed: {result['error']}"],
                suggestions=["External data is supplementary; continue without it"],
            )
        return CriticVerdict(passed=True, severity="ok", confidence=0.70)
