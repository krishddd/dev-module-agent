"""
Metamorphic Tester — Cross-Query Consistency
=============================================
Checks that related queries produce logically consistent results.
"""
import logging, math
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class MetamorphicResult:
    consistent: bool = True
    checks_run: int = 0
    discrepancies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"consistent": self.consistent, "checks_run": self.checks_run,
                "discrepancies": self.discrepancies}


def _dicts_approx_equal(a: dict, b: dict, tol: float = 1e-6) -> bool:
    """Compare two numeric dicts with floating-point tolerance."""
    if a.keys() != b.keys():
        return False
    return all(math.isclose(a[k], b[k], rel_tol=tol) for k in a)


class MetamorphicTester:
    """Test cross-query consistency using metamorphic relations."""

    def __init__(self, agent=None):
        self.agent = agent
        self._history: list[dict] = []

    def record(self, question: str, sql: str, result_summary: dict):
        """Record a query result for future consistency checks."""
        self._history.append({
            "question": question, "sql": sql, **result_summary})

    def test(self, question: str, sql: str, df=None) -> MetamorphicResult:
        """Run metamorphic tests against historical queries."""
        result = MetamorphicResult()
        if df is None or len(self._history) < 1:
            return result

        import pandas as pd
        row_count = len(df) if df is not None else 0
        num_total = df.select_dtypes(include=['number']).sum().to_dict() if df is not None else {}

        # Check: results should not be identical for different questions
        for prev in self._history[-5:]:  # last 5 queries
            if prev["question"] != question:
                prev_totals = prev.get("totals", {})
                if (num_total and prev_totals
                        and prev.get("rows") == row_count
                        and _dicts_approx_equal(num_total, prev_totals)):
                    result.discrepancies.append(
                        f"Identical results for different questions: "
                        f"'{question[:40]}' vs '{prev['question'][:40]}'")
                    result.checks_run += 1

        # Record current query
        self.record(question, sql, {"rows": row_count, "totals": num_total})
        result.consistent = len(result.discrepancies) == 0
        return result
