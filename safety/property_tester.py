"""
Property Tester — Financial Invariant Checks
=============================================
Validates query results against financial domain invariants.
"""
import logging, os
from dataclasses import dataclass, field
import pandas as pd

logger = logging.getLogger(__name__)


@dataclass
class PropertyResult:
    passed: bool = True
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"passed": self.passed, "violations": self.violations,
                "warnings": self.warnings}


class PropertyTester:
    """Test financial invariants on query results."""

    def test(self, df: pd.DataFrame, sql: str, question: str) -> PropertyResult:
        result = PropertyResult()
        if df is None or df.empty:
            result.warnings.append("Empty result set — skipping property tests")
            return result

        self._check_null_amounts(df, result)
        self._check_negative_amounts(df, question, result)
        self._check_date_bounds(df, result)
        self._check_sum_consistency(df, result)
        self._check_row_count(df, result)
        self._check_impossible_ranking(df, result)

        return result

    def _check_null_amounts(self, df: pd.DataFrame, result: PropertyResult):
        """Critical financial columns should not have NULLs."""
        amount_cols = [c for c in df.columns if any(
            kw in c.lower() for kw in ['amount', 'total', 'balance', 'revenue', 'cost', 'price'])]
        for col in amount_cols:
            nulls = df[col].isna().sum()
            if nulls > 0:
                result.warnings.append(f"Column '{col}' has {nulls} NULL values")

    def _check_negative_amounts(self, df: pd.DataFrame, question: str, result: PropertyResult):
        """Revenue/total amounts should generally be positive."""
        q_lower = question.lower()
        if any(kw in q_lower for kw in ['revenue', 'sales', 'income', 'total']):
            for col in df.select_dtypes(include=['number']).columns:
                if any(kw in col.lower() for kw in ['revenue', 'total', 'sales', 'income']):
                    neg = (df[col] < 0).sum()
                    if neg > 0:
                        result.warnings.append(
                            f"Column '{col}' has {neg} negative values in revenue/sales context")

    def _check_date_bounds(self, df: pd.DataFrame, result: PropertyResult):
        """Date values should be within reasonable bounds."""
        date_cols = [c for c in df.columns if any(
            kw in c.lower() for kw in ['date', 'period', 'year', 'month'])]
        for col in date_cols:
            try:
                dates = pd.to_datetime(df[col], errors='coerce')
                if dates.min() < pd.Timestamp('2000-01-01'):
                    result.warnings.append(f"Column '{col}' has dates before year 2000")
                if dates.max() > pd.Timestamp('2030-12-31'):
                    result.warnings.append(f"Column '{col}' has dates after year 2030")
            except Exception:
                pass

    def _check_sum_consistency(self, df: pd.DataFrame, result: PropertyResult):
        """Check if numeric totals are reasonable."""
        num_cols = df.select_dtypes(include=['number']).columns
        for col in num_cols:
            total = df[col].sum()
            if abs(total) > 1e12:  # $1 trillion sanity check
                result.warnings.append(
                    f"Column '{col}' total ({total:,.2f}) seems unreasonably large")

    def _check_row_count(self, df: pd.DataFrame, result: PropertyResult):
        """Warn if result set is suspiciously large or exactly at limit."""
        row_limit = int(os.getenv("SQL_ROW_LIMIT", "1000"))
        if len(df) == row_limit:
            result.warnings.append(f"Result set is exactly {row_limit} rows — may be truncated by LIMIT")
        if len(df) > 10000:
            result.warnings.append(f"Very large result set: {len(df)} rows")

    def _check_impossible_ranking(self, df: pd.DataFrame, result: PropertyResult):
        """
        Detect logically impossible ranking results (EXT06).

        Two invariants:
        1. A rank/position column where ALL rows share the same value is a
           data error — every entity cannot be rank 1 simultaneously.
        2. A rank column with more distinct values than rows is also impossible
           (e.g. gaps caused by a broken DENSE_RANK).
        """
        rank_cols = [c for c in df.columns if any(
            kw in c.lower() for kw in ["rank", "position", "place", "order"])]
        for col in rank_cols:
            try:
                series = df[col].dropna()
                if series.empty:
                    continue
                if series.nunique() == 1 and len(series) > 1:
                    result.violations.append(
                        f"Column '{col}': all {len(series)} rows share the same rank "
                        f"({series.iloc[0]}) — logically impossible ranking"
                    )
                    result.passed = False
                elif series.nunique() > len(series):
                    result.warnings.append(
                        f"Column '{col}': more unique rank values ({series.nunique()}) "
                        f"than rows ({len(series)}) — ranking anomaly"
                    )
            except Exception:
                pass
