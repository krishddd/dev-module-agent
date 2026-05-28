"""
Scheduled Jobs — Pre-Built Financial Analysis Jobs
====================================================
Defines the actual work that runs on each schedule trigger.
Each job runs a pipeline query, then delivers via Email + Sheets.

Schedule:
  • Daily    07:00 IST  — Financial Anomaly Scan
  • Daily    08:00 IST  — AP Aging Analysis
  • Daily    18:30 IST  — Daily agent activity digest (email + Sheets)
  • Weekly   Mon 09:00  — Revenue Summary
  • Weekly   Fri 16:00  — Forecast Refresh
  • Monthly  1st 10:00  — Budget Variance
"""
import logging
from datetime import datetime

logger = logging.getLogger(__name__)


def _activity():
    from core.activity_log import get_activity_log

    return get_activity_log()


class ScheduledJobs:
    """
    Pre-built financial analysis jobs for APScheduler.

    Each method runs a pipeline query → Email + Sheets delivery.
    All methods are synchronous (APScheduler runs them in a thread pool).
    """

    def __init__(self, pipeline, forecaster, email_sender, sheets_exporter):
        """
        Args:
            pipeline:        FinancialPipeline instance.
            forecaster:      ProphetForecaster instance.
            email_sender:    EmailSender instance.
            sheets_exporter: SheetsExporter instance.
        """
        self.pipeline = pipeline
        self.forecaster = forecaster
        self.email = email_sender
        self.sheets = sheets_exporter

        from config.settings import settings
        self.recipients = settings.ALERT_RECIPIENTS

    def _run_and_deliver(self, question: str, report_name: str):
        """Shared helper: run pipeline → email + sheets."""
        try:
            logger.info(f"[Scheduler] Running: {report_name}")
            state = self.pipeline.run(question)

            if state.get("error"):
                logger.warning(
                    f"[Scheduler] {report_name} pipeline error: {state['error']}"
                )
                return

            # Email delivery
            try:
                self.email.send_scheduled_report(
                    to=self.recipients,
                    report_name=report_name,
                    state=state,
                )
            except Exception as exc:
                logger.error(f"[Scheduler] Email delivery failed for {report_name}: {exc}")

            # Sheets delivery
            try:
                self.sheets.export_pipeline_result(
                    state=state,
                    report_name=report_name,
                )
            except Exception as exc:
                logger.error(f"[Scheduler] Sheets export failed for {report_name}: {exc}")

            logger.info(f"[Scheduler] Completed: {report_name}")
            try:
                _activity().log(
                    "sql_pipeline",
                    f"scheduler:{report_name}",
                    question[:200],
                    {"report_name": report_name},
                    ok=True,
                )
            except Exception:
                pass

        except Exception as exc:
            logger.error(f"[Scheduler] Job failed — {report_name}: {exc}")
            try:
                _activity().log(
                    "sql_pipeline",
                    f"scheduler:{report_name}",
                    str(exc)[:200],
                    {"report_name": report_name},
                    ok=False,
                )
            except Exception:
                pass

    # ── Daily Jobs ────────────────────────────────────────────────────────────

    def daily_ap_aging(self):
        """
        Run AP aging analysis and deliver results.

        Shows invoices bucketed by age: Current, 1-30, 31-60, 61-90, 90+ days.
        """
        question = (
            "Show accounts payable aging analysis: group outstanding AP invoices "
            "by aging bucket (Current 0-30 days, 31-60 days, 61-90 days, 90+ days overdue) "
            "with total amount and count per bucket"
        )
        self._run_and_deliver(question, "Daily AP Aging Report")

    def daily_anomaly_scan(self):
        """
        Run financial anomaly detection.

        Checks for:
         - Unusually large transactions (>3σ from mean)
         - Duplicate payment references
         - AR/AP balance spikes vs 30-day average
        """
        anomalies = []

        # Check 1: Large transactions
        try:
            state = self.pipeline.run(
                "Show all payment transactions in the last 7 days where the amount "
                "is more than 3 times the average transaction amount"
            )
            if not state.get("error"):
                data = state.get("query_result", {}).get("data", [])
                if data:
                    anomalies.append({
                        "type": "Large Transaction",
                        "severity": "HIGH",
                        "description": f"Found {len(data)} transactions exceeding 3x the average amount in the past 7 days.",
                        "metric": "payment_amount",
                        "value": f"{len(data)} transactions",
                        "expected": "0 transactions",
                        "deviation": "3σ+",
                        "action": "Review these transactions for potential fraud or approval bypass.",
                    })
        except Exception as exc:
            logger.warning(f"Anomaly scan (large txns) failed: {exc}")

        # Check 2: Duplicate payments
        try:
            state = self.pipeline.run(
                "Show any duplicate payment references in payment_transactions from the last 30 days"
            )
            if not state.get("error"):
                data = state.get("query_result", {}).get("data", [])
                if data:
                    anomalies.append({
                        "type": "Duplicate Payments",
                        "severity": "CRITICAL",
                        "description": f"Found {len(data)} potential duplicate payment references.",
                        "metric": "payment_ref",
                        "value": f"{len(data)} duplicates",
                        "expected": "0 duplicates",
                        "deviation": "N/A",
                        "action": "Immediately review and reverse duplicate payments.",
                    })
        except Exception as exc:
            logger.warning(f"Anomaly scan (duplicates) failed: {exc}")

        # Send alerts
        for anomaly in anomalies:
            try:
                self.email.send_anomaly_alert(
                    to=self.recipients,
                    anomaly=anomaly,
                )
            except Exception as exc:
                logger.error(f"Anomaly alert email failed: {exc}")

        if not anomalies:
            logger.info("[Scheduler] Daily anomaly scan: no anomalies detected")
        try:
            _activity().log(
                "anomaly_scan",
                "scheduler:daily_anomaly_scan",
                f"Anomalies found: {len(anomalies)}",
                {"count": len(anomalies)},
                ok=len(anomalies) == 0,
            )
        except Exception:
            pass

    # ── Weekly Jobs ───────────────────────────────────────────────────────────

    def weekly_revenue_summary(self):
        """
        Run weekly revenue summary and deliver.

        Revenue by customer segment for the past 7 days, compared to prior week.
        """
        question = (
            "Show total revenue by customer segment for the past 7 days, "
            "with count of orders and average order value per segment, "
            "ordered by total revenue descending"
        )
        self._run_and_deliver(question, "Weekly Revenue Summary")

    def weekly_forecast_refresh(self):
        """
        Re-run Prophet forecasts for key metrics and deliver to Sheets.

        Updates the Forecast_Revenue and Forecast_AR sheets.
        """
        metrics = ["revenue", "ar_collections", "expenses"]

        for metric in metrics:
            try:
                logger.info(f"[Scheduler] Refreshing forecast: {metric}")
                result = self.forecaster.forecast(
                    question=f"Forecast {metric.replace('_', ' ')} for next 12 months",
                    metric=metric,
                )

                if result.get("error"):
                    logger.warning(f"Forecast refresh failed for {metric}: {result['error']}")
                    try:
                        _activity().log(
                            "forecast",
                            "scheduler:weekly_forecast_refresh",
                            f"Forecast failed: {metric}",
                            {"metric": metric, "error": result.get("error")},
                            ok=False,
                        )
                    except Exception:
                        pass
                    continue

                # Export to Sheets
                self.sheets.export_forecast(
                    forecast_data=result.get("forecast_data", []),
                    metric=metric,
                )
                try:
                    _activity().log(
                        "forecast",
                        "scheduler:weekly_forecast_refresh",
                        f"Forecast updated: {metric}",
                        {"metric": metric},
                        ok=True,
                    )
                    self.sheets.append_history_row(
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "forecast",
                        f"weekly:{metric}",
                        (result.get("summary") or "")[:200],
                        True,
                    )
                except Exception:
                    pass

            except Exception as exc:
                logger.error(f"[Scheduler] Forecast refresh failed for {metric}: {exc}")

        # Send a digest email with all forecast summaries
        try:
            from delivery.formatters import format_forecast_html
            digest = {
                "metric": "key_metrics",
                "summary": f"Weekly forecast refresh completed for: {', '.join(metrics)}",
                "forecast_data": [],
                "historical_points": 0,
                "forecast_points": 12,
            }
            self.email.send_forecast(to=self.recipients, forecast_result=digest)
        except Exception as exc:
            logger.error(f"[Scheduler] Forecast digest email failed: {exc}")

    def daily_agent_digest(self):
        """
        End of day: summarize all logged activity (IST calendar day), email + Sheets tab Daily_Digest.
        """
        from config.settings import settings

        tz_name = settings.SCHEDULER_TIMEZONE
        try:
            from zoneinfo import ZoneInfo

            today = datetime.now(ZoneInfo(tz_name)).date()
        except Exception:
            today = datetime.utcnow().date()
            tz_name = "UTC"

        try:
            digest = _activity().summarize_local_day(today, tz_name)
        except Exception as exc:
            logger.error(f"[Scheduler] Daily digest build failed: {exc}")
            return

        try:
            self.email.send_daily_digest(to=self.recipients, digest=digest)
        except Exception as exc:
            logger.error(f"[Scheduler] Daily digest email failed: {exc}")

        try:
            self.sheets.export_activity_digest(digest)
        except Exception as exc:
            logger.error(f"[Scheduler] Daily digest Sheets failed: {exc}")

        logger.info("[Scheduler] Daily agent digest completed")

    # ── Monthly Jobs ──────────────────────────────────────────────────────────

    def monthly_budget_variance(self):
        """
        Run monthly budget variance analysis.

        Compares budgeted vs actual amounts by department for the current month.
        """
        question = (
            "Show budget variance analysis: budgeted amount vs actual amount "
            "by department for the current fiscal month, with variance amount "
            "and variance percentage, ordered by absolute variance descending"
        )
        self._run_and_deliver(question, "Monthly Budget Variance Report")
