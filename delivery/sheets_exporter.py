"""
Google Sheets Exporter
========================
Export query results, forecasts, and anomaly reports to Google Sheets.
Creates separate tabs for different output types in the configured spreadsheet.

~50 lines of core logic. Uses gspread for clean API.
"""
import logging
from datetime import datetime
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)


class SheetsExporter:
    """
    Export DataFrames and reports to Google Sheets.

    Uses the existing token.json from auth_google.py.
    Fixes B1: SCOPES imported from config.settings, not a bare variable.
    """

    def __init__(
        self,
        token_path: Optional[str] = None,
        spreadsheet_id: Optional[str] = None,
    ):
        from config.settings import settings  # B1 fix — explicit import

        self.token_path = token_path or settings.TOKEN_PATH
        self.spreadsheet_id = spreadsheet_id or settings.SPREADSHEET_ID
        self._scopes = settings.ALL_SCOPES
        self._client = None

    def _get_client(self):
        """Lazy-init gspread client with token refresh."""
        if self._client is not None:
            return self._client

        import gspread
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request

        creds = Credentials.from_authorized_user_file(
            self.token_path, self._scopes
        )
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            with open(self.token_path, "w") as f:
                f.write(creds.to_json())
            logger.info("Sheets token refreshed and saved")

        self._client = gspread.authorize(creds)
        return self._client

    def _get_or_create_worksheet(self, sheet_name: str, rows: int = 1000, cols: int = 26):
        """Get existing worksheet or create new one."""
        client = self._get_client()
        spreadsheet = client.open_by_key(self.spreadsheet_id)

        try:
            worksheet = spreadsheet.worksheet(sheet_name)
        except Exception:
            # Worksheet doesn't exist — create it
            worksheet = spreadsheet.add_worksheet(
                title=sheet_name, rows=rows, cols=cols
            )
            logger.info(f"Created new worksheet: '{sheet_name}'")

        return worksheet

    def export_dataframe(
        self,
        df: pd.DataFrame,
        sheet_name: str,
        mode: str = "replace",
        include_timestamp: bool = True,
    ) -> dict:
        """
        Write a DataFrame to a Google Sheets tab.

        Args:
            df:          pandas DataFrame to export.
            sheet_name:  Name of the worksheet tab.
            mode:        'replace' clears the sheet first; 'append' adds rows.
            include_timestamp: Add a timestamp header row.

        Returns:
            Dict with status, sheet_name, rows_written.
        """
        if df is None or df.empty:
            logger.warning(f"Empty DataFrame — skipping export to '{sheet_name}'")
            return {"status": "skipped", "reason": "empty_dataframe"}

        try:
            ws = self._get_or_create_worksheet(sheet_name)

            # Prepare data
            # Convert all values to strings to avoid serialization issues
            header = list(df.columns)
            rows = df.fillna("").astype(str).values.tolist()

            if mode == "replace":
                ws.clear()

                all_rows = []
                if include_timestamp:
                    all_rows.append(
                        [f"Updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')}"]
                    )
                    all_rows.append([])  # blank row
                all_rows.append(header)
                all_rows.extend(rows)

                ws.update(range_name="A1", values=all_rows)
            else:
                # Append mode
                existing = ws.get_all_values()
                if not existing:
                    # Sheet is empty — add header first
                    ws.append_row(header)
                ws.append_rows(rows)

            logger.info(
                f"Exported {len(rows)} rows to '{sheet_name}' (mode={mode})"
            )
            return {
                "status": "exported",
                "sheet_name": sheet_name,
                "rows_written": len(rows),
                "spreadsheet_id": self.spreadsheet_id,
            }

        except Exception as exc:
            logger.error(f"Sheets export failed for '{sheet_name}': {exc}")
            raise

    def export_forecast(
        self, forecast_data: list[dict], metric: str, sheet_name: str = None
    ) -> dict:
        """
        Write Prophet forecast results to a dedicated sheet tab.

        Args:
            forecast_data: List of dicts from ProphetForecaster (ds, yhat, ...).
            metric:        Metric name (used for default sheet name).
            sheet_name:    Override sheet tab name.
        """
        sheet_name = sheet_name or f"Forecast_{metric.title()}"
        df = pd.DataFrame(forecast_data)
        return self.export_dataframe(df, sheet_name, mode="replace")

    def export_pipeline_result(
        self, state: dict, report_name: str
    ) -> dict:
        """
        Append a formatted pipeline block to the 'SQL_Reports' tab and a one-line
        summary row to 'Agent_History'.
        """
        query_result = state.get("query_result", {})
        data = query_result.get("data") or query_result.get("preview") or []

        if not data:
            return {"status": "skipped", "reason": "no_data"}

        df = pd.DataFrame(data)

        # ── Tab 1: detailed SQL reports (running log)
        ws = self._get_or_create_worksheet("SQL_Reports")
        rows = []
        rows.append([f"═══ {report_name} ═══"])
        rows.append([f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')}"])
        rows.append([f"Question: {state.get('question', 'N/A')}"])
        rows.append([f"SQL: {state.get('generated_sql', 'N/A')}"])
        rows.append([])
        rows.append(list(df.columns))
        rows.extend(df.fillna("").astype(str).values.tolist())
        rows.append([])
        interp = state.get("interpretation", {})
        if interp.get("short_answer"):
            rows.append([f"Answer: {interp['short_answer']}"])
        if interp.get("summary"):
            rows.append([f"Summary: {interp['summary']}"])
        rows.append([])
        rows.append([])
        ws.append_rows(rows)

        # ── Tab 2: one-line history for scanning
        self.append_history_row(
            ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            event_type="sql_pipeline",
            source=report_name[:80],
            title=(state.get("question") or "")[:200],
            ok=not bool(state.get("error")),
        )

        logger.info(f"Pipeline result '{report_name}' appended to SQL_Reports + Agent_History")
        return {
            "status": "exported",
            "sheet_name": "SQL_Reports",
            "rows_written": len(rows),
        }

    def export_agent_result(self, report: dict, question: str, snap_id: str = "") -> dict:
        """Append ReAct Agent results to the 'Agent_Reports' tab."""
        ws = self._get_or_create_worksheet("Agent_Reports")
        rows = []
        rows.append([f"═══ Agent Run: {snap_id} ═══"])
        rows.append([f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')}"])
        rows.append([f"Question: {question}"])
        
        sources_str = ", ".join(report.get("sources", [])) if report.get("sources") else "None"
        rows.append([f"Sources: {sources_str}"])
        rows.append([])
        
        headline = report.get("headline", "")
        summary = report.get("executive_summary", "")
        rows.append(["Headline:", headline])
        rows.append(["Summary:", summary])
        rows.append([])
        
        rows.append(["Key Findings:"])
        for kf in report.get("key_findings", []):
            rows.append(["", kf])
            
        rows.append(["Recommendations:"])
        for rec in report.get("recommendations", []):
            rows.append(["", rec])
            
        rows.append([])
        rows.append([])
        ws.append_rows(rows)
        
        self.append_history_row(
            ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            event_type="agent_run",
            source=snap_id or "Agent",
            title=question[:200],
            ok=not report.get("partial", False)
        )
        logger.info(f"Agent result '{snap_id}' appended to Agent_Reports")
        return {
            "status": "exported",
            "sheet_name": "Agent_Reports",
            "rows_written": len(rows),
        }

    def append_history_row(
        self,
        ts: str,
        event_type: str,
        source: str,
        title: str,
        ok: bool = True,
    ) -> dict:
        """Append a single timeline row to Agent_History (create tab if needed)."""
        ws = self._get_or_create_worksheet("Agent_History")
        if not ws.get_all_values():
            ws.append_row(["Timestamp", "Event_type", "Source", "Title", "OK"])
        ws.append_row([ts, event_type, source, title, "yes" if ok else "no"])
        return {"status": "exported", "sheet_name": "Agent_History"}

    def export_activity_digest(self, digest: dict) -> dict:
        """
        Replace the 'Daily_Digest' tab with today's summary table + event list.
        """
        day = digest.get("date", "")
        total = digest.get("total_events", 0)
        by_type = digest.get("by_type", {})
        events = digest.get("events", [])

        rows: list[list] = [
            [f"Daily digest — {day}"],
            [f"Total events: {total}"],
            [],
            ["Type", "Count"],
        ]
        for k, v in sorted(by_type.items()):
            rows.append([k, str(v)])
        rows.extend([[], ["Time (UTC)", "Event type", "Source", "Title", "OK"]])
        for e in events[-200:]:
            rows.append(
                [
                    str(e.get("ts", ""))[:22],
                    str(e.get("event_type", "")),
                    str(e.get("source", ""))[:60],
                    str(e.get("title", ""))[:120],
                    "yes" if e.get("ok") else "no",
                ]
            )

        ws = self._get_or_create_worksheet("Daily_Digest")
        ws.clear()
        ws.update("A1", rows)
        return {"status": "exported", "sheet_name": "Daily_Digest", "rows": len(rows)}

    def export_simulation_result(self, result: dict, description: str = "") -> dict:
        """Append MESA monthly projections to the Simulations tab."""
        mp = result.get("monthly_projections") or []
        if not mp:
            ws = self._get_or_create_worksheet("Simulations")
            ws.append_row(
                [
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "simulation",
                    description or result.get("description", "")[:100],
                    (result.get("summary") or "")[:500],
                ]
            )
            return {"status": "exported", "sheet_name": "Simulations", "mode": "note_only"}
        df = pd.DataFrame(mp)
        return self.export_dataframe(
            df,
            "Simulations",
            mode="append",
            include_timestamp=True,
        )

    def health_check(self) -> dict:
        """Verify Google Sheets API connectivity."""
        try:
            client = self._get_client()
            ss = client.open_by_key(self.spreadsheet_id)
            return {
                "status": "healthy",
                "title": ss.title,
                "tabs": [ws.title for ws in ss.worksheets()],
            }
        except Exception as exc:
            return {"status": "unhealthy", "error": str(exc)}
