"""
Email Sender — Gmail API Delivery
===================================
Sends pipeline results, anomaly alerts, and forecast reports
via Gmail using the existing OAuth token.

~30 lines of core logic. Zero SMTP config needed.
"""
import base64
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from typing import Optional

logger = logging.getLogger(__name__)


class EmailSender:
    """
    Send pipeline results and alerts via Gmail API.

    Uses the existing token.json from auth_google.py.
    Fixes B1: SCOPES imported from config.settings, not a bare variable.
    """

    def __init__(
        self,
        token_path: Optional[str] = None,
        sender_email: Optional[str] = None,
    ):
        from config.settings import settings  # B1 fix — explicit import

        self.token_path = token_path or settings.TOKEN_PATH
        self.sender_email = sender_email or settings.SENDER_EMAIL
        # Use full OAuth scope union so token.json from auth_google.py (Gmail + Sheets) refreshes correctly
        self._scopes = settings.ALL_SCOPES
        self._service = None

    def _get_service(self):
        """Lazy-init Gmail API service with token refresh."""
        if self._service is not None:
            return self._service

        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build

        creds = Credentials.from_authorized_user_file(
            self.token_path, self._scopes
        )
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            # Save refreshed token
            with open(self.token_path, "w") as f:
                f.write(creds.to_json())
            logger.info("Gmail token refreshed and saved")

        self._service = build("gmail", "v1", credentials=creds)
        return self._service

    def send_result(
        self,
        to: list[str],
        subject: str,
        body_html: str,
        body_text: str = "",
        attachments: list = None,
    ) -> dict:
        """
        Send a pipeline result as a formatted HTML email.

        Args:
            to:          List of recipient email addresses.
            subject:     Email subject line.
            body_html:   HTML body content.
            body_text:   Plain-text fallback (optional).
            attachments: List of (filename, content_bytes) tuples (optional).

        Returns:
            Gmail API send response dict.
        """
        msg = MIMEMultipart("alternative")
        msg["From"] = self.sender_email
        msg["To"] = ", ".join(to)
        msg["Subject"] = subject

        # Attach text and HTML parts
        if body_text:
            msg.attach(MIMEText(body_text, "plain"))
        msg.attach(MIMEText(body_html, "html"))

        # Attach files if provided
        if attachments:
            for filename, content_bytes in attachments:
                part = MIMEBase("application", "octet-stream")
                part.set_payload(content_bytes)
                encoders.encode_base64(part)
                part.add_header(
                    "Content-Disposition", f'attachment; filename="{filename}"'
                )
                msg.attach(part)

        # Encode and send
        raw_msg = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")

        try:
            service = self._get_service()
            result = (
                service.users()
                .messages()
                .send(userId="me", body={"raw": raw_msg})
                .execute()
            )
            logger.info(
                f"Email sent: {subject} → {', '.join(to)} "
                f"(id={result.get('id')})"
            )
            return result
        except Exception as exc:
            logger.error(f"Email send failed: {exc}")
            raise

    def send_anomaly_alert(
        self, to: list[str], anomaly: dict
    ) -> dict:
        """
        Send an anomaly detection alert with severity color-coding.

        Args:
            to:      List of recipient emails.
            anomaly: Dict with keys: type, severity, description, metric, value.
        """
        from delivery.formatters import format_anomaly_alert_html

        severity = anomaly.get("severity", "MEDIUM")
        subject = f"⚠️ Financial Anomaly [{severity}]: {anomaly.get('type', 'Unknown')}"
        body_html = format_anomaly_alert_html(anomaly)

        return self.send_result(to=to, subject=subject, body_html=body_html)

    def send_forecast(
        self, to: list[str], forecast_result: dict
    ) -> dict:
        """
        Send Prophet forecast results with summary.

        Args:
            to:              List of recipient emails.
            forecast_result: Dict from ProphetForecaster.forecast().
        """
        from delivery.formatters import format_forecast_html

        metric = forecast_result.get("metric", "financial")
        subject = f"📊 Forecast Report: {metric.replace('_', ' ').title()}"
        body_html = format_forecast_html(forecast_result)

        return self.send_result(to=to, subject=subject, body_html=body_html)

    def send_daily_digest(self, to: list[str], digest: dict) -> dict:
        """
        End-of-day email: SQL runs, forecasts, simulations, scheduler jobs.
        """
        from delivery.formatters import format_daily_digest_html

        day = digest.get("date", "")
        total = digest.get("total_events", 0)
        subject = f"📅 Financial Agent — daily activity ({day}) · {total} events"
        body_html = format_daily_digest_html(digest)
        plain = (
            f"Daily digest for {day}\n"
            f"Total events: {total}\n"
            f"By type: {digest.get('by_type', {})}\n"
        )
        return self.send_result(to=to, subject=subject, body_html=body_html, body_text=plain)

    def send_scheduled_report(
        self, to: list[str], report_name: str, state: dict
    ) -> dict:
        """
        Send a scheduled pipeline report (AP aging, revenue summary, etc.).

        Args:
            to:          List of recipient emails.
            report_name: Human-readable report name.
            state:       Pipeline state dict from FinancialPipeline.run().
        """
        from delivery.formatters import format_pipeline_result_html

        subject = f"📋 {report_name} — {__import__('datetime').date.today()}"
        body_html = format_pipeline_result_html(state, report_name)

        return self.send_result(to=to, subject=subject, body_html=body_html)

    def send_agent_report(
        self, to: list[str], report: dict, question: str, snap_id: str = ""
    ) -> dict:
        """
        Send a finalized ReAct agent report to the specified recipients.
        """
        from delivery.formatters import format_agent_report_html

        subject = f"🤖 Agent Analysis Complete: {report.get('headline', 'Report')}"
        body_html = format_agent_report_html(report, question, snap_id)

        return self.send_result(to=to, subject=subject, body_html=body_html)

    def health_check(self) -> dict:
        """Verify Gmail API connectivity."""
        try:
            svc = self._get_service()
            labels = (
                svc.users().labels().list(userId="me").execute().get("labels", [])
            )
            return {"status": "healthy", "labels_count": len(labels)}
        except Exception as exc:
            return {"status": "unhealthy", "error": str(exc)}
