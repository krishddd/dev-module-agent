"""
Prophet Forecaster — Time-Series Forecasting from DuckDB Data
==============================================================
Runs Prophet locally against your 5+ years of financial data.
Takes under 10 seconds per model. Gives answers SQL literally cannot.

Trigger: forward-looking keywords detected by intent_detector.py
Output: forecast DataFrame, NL summary, Plotly chart code
"""
import logging
from datetime import datetime
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

# Type hint for DomainProfile (imported dynamically to avoid circular imports)
try:
    from core.domain_profile import DomainProfile
except ImportError:
    DomainProfile = None


# ══════════════════════════════════════════════════════════════════════════════
# DuckDB EXTRACTION QUERIES — maps metric keys to time-series SQL
# ══════════════════════════════════════════════════════════════════════════════

_EXTRACTION_QUERIES = {
    "revenue": """
        SELECT date_trunc('month', order_date)::DATE AS ds,
               SUM(total_amount) AS y
        FROM sales_orders
        WHERE status NOT IN ('CANCELLED', 'DRAFT')
        GROUP BY ds ORDER BY ds
    """,
    "ar_collections": """
        SELECT date_trunc('month', payment_date)::DATE AS ds,
               SUM(payment_amount) AS y
        FROM accounts_receivable
        WHERE payment_date IS NOT NULL
        GROUP BY ds ORDER BY ds
    """,
    "ap_payments": """
        SELECT date_trunc('month', payment_date)::DATE AS ds,
               SUM(payment_amount) AS y
        FROM accounts_payable
        WHERE payment_date IS NOT NULL
        GROUP BY ds ORDER BY ds
    """,
    "expenses": """
        SELECT date_trunc('month', entry_date)::DATE AS ds,
               SUM(debit_amount) AS y
        FROM general_ledger gl
        JOIN chart_of_accounts coa ON gl.account_id = coa.account_id
        WHERE coa.account_type = 'EXPENSE'
        GROUP BY ds ORDER BY ds
    """,
    "cash_flow": """
        SELECT date_trunc('month', payment_date)::DATE AS ds,
               SUM(CASE WHEN payment_type = 'INBOUND' THEN amount
                        ELSE -amount END) AS y
        FROM payment_transactions
        WHERE status = 'COMPLETED'
        GROUP BY ds ORDER BY ds
    """,
    "profit": """
        SELECT date_trunc('month', entry_date)::DATE AS ds,
               SUM(credit_amount) - SUM(debit_amount) AS y
        FROM general_ledger gl
        JOIN chart_of_accounts coa ON gl.account_id = coa.account_id
        WHERE coa.account_type IN ('REVENUE', 'EXPENSE')
        GROUP BY ds ORDER BY ds
    """,
}


class ProphetForecaster:
    """
    Runs Prophet time-series forecasting against DuckDB data.

    Supports both hardcoded metrics (fallback) and dynamic domain profiles.
    When a DomainProfile is provided with time_series_metrics, those metrics
    are used; otherwise, _EXTRACTION_QUERIES serves as fallback.

    Usage:
        forecaster = ProphetForecaster(db)
        if forecaster.detect_forecast_intent(question):
            result = forecaster.forecast(question, llm)

        # With dynamic profile:
        forecaster = ProphetForecaster(db, domain_profile=profile)
        result = forecaster.forecast(question, llm)
    """

    def __init__(
        self,
        db,
        periods: int = 12,
        frequency: str = "MS",
        domain_profile: Optional['DomainProfile'] = None,
    ):
        """
        Args:
            db:             DatabaseConnector instance.
            periods:        Number of periods to forecast (default 12 months).
            frequency:      Prophet frequency string (default 'MS' = Month Start).
            domain_profile: Optional DomainProfile with time_series_metrics.
        """
        self.db = db
        self.periods = periods
        self.frequency = frequency
        self.profile = domain_profile

    def _get_metric_queries(self) -> dict:
        """
        Get metric queries: profile.time_series_metrics if available,
        else _EXTRACTION_QUERIES (backward compatibility).

        Returns:
            dict mapping metric names to SQL queries.
        """
        if self.profile and hasattr(self.profile, "has_time_series"):
            if self.profile.has_time_series and hasattr(
                self.profile, "time_series_metrics"
            ):
                logger.info(
                    "Using time_series_metrics from domain profile "
                    f"({len(self.profile.time_series_metrics)} metrics)"
                )
                return self.profile.time_series_metrics

        # Fallback to hardcoded extraction queries
        logger.info(
            "Using fallback _EXTRACTION_QUERIES "
            f"({len(_EXTRACTION_QUERIES)} metrics)"
        )
        return _EXTRACTION_QUERIES

    def detect_forecast_intent(self, question: str) -> bool:
        """Check if a question is forward-looking."""
        from forecasting.intent_detector import is_forecast_question
        return is_forecast_question(question)

    def extract_time_series(
        self, metric: str, min_rows: int = 12
    ) -> Optional[pd.DataFrame]:
        """
        Extract a time-series DataFrame (ds, y) from DuckDB for the
        given metric. Returns None if insufficient data.

        Uses _get_metric_queries() to select between profile metrics
        and fallback hardcoded queries.
        """
        metric_queries = self._get_metric_queries()
        query = metric_queries.get(metric)
        if not query:
            logger.warning(f"No extraction query for metric: {metric}")
            return None

        try:
            df = self.db.execute(query)
            if df is None or len(df) < min_rows:
                logger.warning(
                    f"Insufficient data for '{metric}': "
                    f"{len(df) if df is not None else 0} rows (need {min_rows})"
                )
                return None

            # Ensure correct types
            df["ds"] = pd.to_datetime(df["ds"])
            df["y"] = pd.to_numeric(df["y"], errors="coerce")
            df = df.dropna(subset=["y"]).sort_values("ds").reset_index(drop=True)

            logger.info(
                f"Extracted {len(df)} monthly data points for '{metric}' "
                f"({df['ds'].min().date()} → {df['ds'].max().date()})"
            )
            return df

        except Exception as exc:
            logger.error(f"Time series extraction failed for '{metric}': {exc}")
            return None

    def get_available_metrics(self) -> list:
        """
        Return all available metric names (from profile or fallback).

        Returns:
            List of metric name strings available for forecasting.
        """
        metric_queries = self._get_metric_queries()
        return list(metric_queries.keys())

    def check_time_series_suitability(self) -> dict:
        """
        Check if the database contains suitable time-series data for forecasting.

        Returns:
            dict with keys:
                - suitable: bool (True if time-series data exists)
                - metrics: list[str] (available metric names if suitable)
                - message: str (human-readable explanation)
        """
        metric_queries = self._get_metric_queries()

        if not metric_queries:
            return {
                "suitable": False,
                "metrics": [],
                "message": (
                    "This database does not contain time-series data suitable for "
                    "forecasting. No metrics are defined or available."
                ),
            }

        # Try to verify at least one metric has data
        for metric in metric_queries.keys():
            try:
                test_df = self.extract_time_series(metric, min_rows=1)
                if test_df is not None and len(test_df) > 0:
                    return {
                        "suitable": True,
                        "metrics": self.get_available_metrics(),
                        "message": (
                            f"This database contains suitable time-series data. "
                            f"{len(metric_queries)} metrics available for forecasting."
                        ),
                    }
            except Exception:
                continue

        return {
            "suitable": False,
            "metrics": [],
            "message": (
                "This database does not contain time-series data suitable for "
                "forecasting. No queryable time-series metrics found."
            ),
        }

    def _fit_and_predict(self, df: pd.DataFrame) -> pd.DataFrame:
        """Fit a Prophet model and return forecast DataFrame."""
        from prophet import Prophet

        # Suppress Prophet's verbose stdout
        model = Prophet(
            yearly_seasonality=True,
            weekly_seasonality=False,
            daily_seasonality=False,
            changepoint_prior_scale=0.05,  # conservative for financial data
        )
        model.fit(df)

        future = model.make_future_dataframe(
            periods=self.periods, freq=self.frequency
        )
        forecast = model.predict(future)

        return forecast[["ds", "yhat", "yhat_lower", "yhat_upper"]]

    def _generate_summary(
        self, question: str, metric: str,
        historical: pd.DataFrame, forecast_df: pd.DataFrame,
        llm=None,
    ) -> str:
        """Generate a natural-language summary of the forecast."""
        # Extract key numbers
        last_actual = historical["y"].iloc[-1]
        last_date = historical["ds"].iloc[-1].strftime("%B %Y")
        next_pred = forecast_df.iloc[len(historical)]["yhat"]
        next_date = forecast_df.iloc[len(historical)]["ds"].strftime("%B %Y")
        final_pred = forecast_df.iloc[-1]["yhat"]
        final_date = forecast_df.iloc[-1]["ds"].strftime("%B %Y")

        # Trend
        pct_change = ((final_pred - last_actual) / abs(last_actual)) * 100

        summary = (
            f"Based on historical data through {last_date}, the {metric.replace('_', ' ')} "
            f"forecast projects the following:\n\n"
            f"• Last actual value: ${last_actual:,.2f} ({last_date})\n"
            f"• Next period forecast: ${next_pred:,.2f} ({next_date})\n"
            f"• {self.periods}-month projection: ${final_pred:,.2f} ({final_date})\n"
            f"• Overall trend: {'↑' if pct_change > 0 else '↓'} "
            f"{abs(pct_change):.1f}% over the projection period\n"
        )

        # Use LLM for richer interpretation if available
        if llm:
            try:
                # Get dynamic dialect display
                dialect_display = self.db.get_dialect_display()
                system_prompt = (
                    f"You are a senior {dialect_display} data expert interpreting a "
                    "time-series forecast. Be concise and data-driven."
                )

                llm_summary = llm.generate(
                    prompt=(
                        f"Question: {question}\n\n"
                        f"The Prophet forecast for '{metric}' shows:\n{summary}\n\n"
                        f"Confidence interval for final period: "
                        f"${forecast_df.iloc[-1]['yhat_lower']:,.2f} — "
                        f"${forecast_df.iloc[-1]['yhat_upper']:,.2f}\n\n"
                        "Provide a 2-3 sentence executive interpretation of this "
                        "forecast. Be specific with numbers. Professional tone."
                    ),
                    system=system_prompt,
                    temperature=0.3,
                    max_tokens=300,
                )
                summary = llm_summary
            except Exception as exc:
                logger.warning(f"LLM forecast summary failed: {exc}")

        return summary

    def _generate_chart_code(
        self, metric: str, historical: pd.DataFrame,
        forecast_df: pd.DataFrame,
    ) -> str:
        """Generate Plotly chart code for the forecast visualization."""
        return f"""
import plotly.graph_objects as go
import pandas as pd

# Historical data
hist_ds = {historical['ds'].dt.strftime('%Y-%m-%d').tolist()}
hist_y = {historical['y'].round(2).tolist()}

# Forecast data (future only)
fcast_ds = {forecast_df['ds'].dt.strftime('%Y-%m-%d').tolist()[len(historical):]}
fcast_y = {forecast_df['yhat'].round(2).tolist()[len(historical):]}
fcast_lower = {forecast_df['yhat_lower'].round(2).tolist()[len(historical):]}
fcast_upper = {forecast_df['yhat_upper'].round(2).tolist()[len(historical):]}

fig = go.Figure()

# Historical line
fig.add_trace(go.Scatter(
    x=hist_ds, y=hist_y,
    mode='lines+markers', name='Historical',
    line=dict(color='#4F8EF7', width=2),
    marker=dict(size=4),
))

# Forecast line
fig.add_trace(go.Scatter(
    x=fcast_ds, y=fcast_y,
    mode='lines+markers', name='Forecast',
    line=dict(color='#FF6B6B', width=2, dash='dash'),
    marker=dict(size=4),
))

# Confidence interval
fig.add_trace(go.Scatter(
    x=fcast_ds + fcast_ds[::-1],
    y=fcast_upper + fcast_lower[::-1],
    fill='toself', fillcolor='rgba(255,107,107,0.15)',
    line=dict(color='rgba(255,107,107,0)'),
    name='95% Confidence',
))

fig.update_layout(
    title='{metric.replace("_", " ").title()} — Forecast',
    xaxis_title='Date', yaxis_title='Amount ($)',
    template='plotly_dark',
    hovermode='x unified',
    legend=dict(orientation='h', yanchor='bottom', y=1.02),
)
"""

    def forecast(
        self, question: str, llm=None, metric: str = None
    ) -> dict:
        """
        Full forecast pipeline: detect metric → extract → fit → predict → summarize.

        Supports both profile-based metrics and hardcoded fallback metrics.

        Args:
            question: User's forward-looking question.
            llm:      OllamaLLM instance for richer interpretation (optional).
            metric:   Override the auto-detected metric.

        Returns:
            Dict with keys: question, metric, is_forecast, forecast_data,
            summary, chart_code, historical_points, forecast_points.
            All values are JSON-serializable (B4 fix).
        """
        from forecasting.intent_detector import detect_forecast_metric

        if metric is None:
            metric = detect_forecast_metric(question)

        result = {
            "question": question,
            "metric": metric,
            "is_forecast": True,
            "forecast_data": None,
            "summary": "",
            "chart_code": None,
            "historical_points": 0,
            "forecast_points": self.periods,
            "error": None,
        }

        # Extract historical time series
        historical = self.extract_time_series(metric)
        if historical is None or len(historical) < 12:
            result["error"] = (
                f"Insufficient historical data for '{metric}' forecasting. "
                f"Need at least 12 monthly data points."
            )
            result["summary"] = result["error"]
            return result

        result["historical_points"] = len(historical)

        # Fit Prophet and predict
        try:
            logger.info(f"Fitting Prophet model for '{metric}' ...")
            forecast_df = self._fit_and_predict(historical)
            logger.info(
                f"Prophet forecast complete: {len(forecast_df)} total points "
                f"({len(historical)} historical + {self.periods} forecast)"
            )
        except Exception as exc:
            result["error"] = f"Prophet model fitting failed: {exc}"
            result["summary"] = result["error"]
            logger.error(result["error"])
            return result

        # B4 fix: Convert forecast DataFrame to serializable records
        result["forecast_data"] = forecast_df.to_dict(orient="records")
        # Convert Timestamps to strings for JSON serialization
        for row in result["forecast_data"]:
            row["ds"] = row["ds"].strftime("%Y-%m-%d")

        # Generate summary
        result["summary"] = self._generate_summary(
            question, metric, historical, forecast_df, llm
        )

        # Generate chart code
        result["chart_code"] = self._generate_chart_code(
            metric, historical, forecast_df
        )

        return result
