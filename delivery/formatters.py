"""
Email Formatters — HTML Templates for Delivery
================================================
Produces clean, professional HTML emails for:
 • Pipeline query results
 • Anomaly alerts (severity-coded)
 • Prophet forecast reports
"""
from datetime import datetime


# ══════════════════════════════════════════════════════════════════════════════
# SHARED STYLES
# ══════════════════════════════════════════════════════════════════════════════

_STYLE = """
<style>
  body { font-family: 'Segoe UI', Arial, sans-serif; margin: 0; padding: 0; background: #f5f5f5; }
  .container { max-width: 680px; margin: 20px auto; background: #ffffff; border-radius: 8px;
               box-shadow: 0 2px 12px rgba(0,0,0,0.08); overflow: hidden; }
  .header { padding: 24px 32px; color: #fff; }
  .header h1 { margin: 0; font-size: 22px; font-weight: 600; }
  .header p { margin: 6px 0 0; opacity: 0.85; font-size: 14px; }
  .body { padding: 24px 32px; color: #333; font-size: 14px; line-height: 1.6; }
  .section-title { font-size: 16px; font-weight: 600; color: #1a1a1a; margin: 20px 0 8px; }
  .metric { display: inline-block; padding: 8px 16px; margin: 4px; border-radius: 6px;
            background: #f0f4ff; font-weight: 500; }
  table { width: 100%; border-collapse: collapse; margin: 12px 0; }
  th { background: #f8f9fa; padding: 10px 12px; text-align: left; font-weight: 600;
       border-bottom: 2px solid #e0e0e0; font-size: 13px; }
  td { padding: 8px 12px; border-bottom: 1px solid #f0f0f0; font-size: 13px; }
  tr:hover td { background: #f8f9ff; }
  .insight { padding: 6px 0; padding-left: 16px; border-left: 3px solid #4F8EF7; margin: 6px 0; }
  .footer { padding: 16px 32px; background: #f8f9fa; color: #888; font-size: 12px;
            border-top: 1px solid #eee; }
  .badge { display: inline-block; padding: 4px 10px; border-radius: 12px; font-size: 12px;
           font-weight: 600; color: #fff; }
  .badge-critical { background: #e53935; }
  .badge-high { background: #ff6b35; }
  .badge-medium { background: #ffc107; color: #333; }
  .badge-low { background: #4caf50; }
</style>
"""


def _severity_color(severity: str) -> str:
    return {
        "CRITICAL": "#e53935",
        "HIGH": "#ff6b35",
        "MEDIUM": "#ffc107",
        "LOW": "#4caf50",
    }.get(severity.upper(), "#888888")


def _severity_badge(severity: str) -> str:
    css_class = f"badge-{severity.lower()}"
    return f'<span class="badge {css_class}">{severity.upper()}</span>'


# ══════════════════════════════════════════════════════════════════════════════
# PIPELINE RESULT EMAIL
# ══════════════════════════════════════════════════════════════════════════════

def format_pipeline_result_html(state: dict, report_name: str = "Query Result") -> str:
    """Convert a pipeline state dict into a professional HTML email body."""
    question = state.get("question", "N/A")
    sql = state.get("generated_sql", "N/A")
    query_result = state.get("query_result", {})
    interp = state.get("interpretation", {})
    report = state.get("report", {})
    rows = query_result.get("rows", 0)
    columns = query_result.get("columns", [])
    data = query_result.get("data") or query_result.get("preview") or []

    # Build data table (max 20 rows)
    table_html = ""
    if data and columns:
        table_html = "<table>"
        table_html += "<tr>" + "".join(f"<th>{c}</th>" for c in columns) + "</tr>"
        for row in data[:20]:
            table_html += "<tr>"
            for c in columns:
                val = row.get(c, "")
                if isinstance(val, (int, float)):
                    val = f"{val:,.2f}" if isinstance(val, float) else f"{val:,}"
                table_html += f"<td>{val}</td>"
            table_html += "</tr>"
        table_html += "</table>"
        if rows > 20:
            table_html += f'<p style="color:#888;">Showing 20 of {rows} rows</p>'

    # Insights
    insights_html = ""
    for insight in interp.get("insights", []):
        insights_html += f'<div class="insight">{insight}</div>'

    # Recommendations
    recs_html = ""
    for rec in report.get("recommendations", []):
        recs_html += f'<div class="insight">{rec}</div>'

    sa = interp.get("short_answer") or ""
    su = interp.get("summary") or ""
    if sa or su:
        if sa and su and sa != su:
            answer_html = (
                '<div class="section-title">Answer</div>'
                f'<p style="font-size:16px;font-weight:600;">{sa}</p>'
                '<div class="section-title">Details</div>'
                f"<p>{su}</p>"
            )
        else:
            answer_html = (
                '<div class="section-title">Summary</div>'
                f"<p>{sa or su}</p>"
            )
    else:
        answer_html = ""

    return f"""<!DOCTYPE html><html><head>{_STYLE}</head><body>
<div class="container">
  <div class="header" style="background: linear-gradient(135deg, #4F8EF7, #2D6FE0);">
    <h1>📋 {report_name}</h1>
    <p>{datetime.now().strftime('%B %d, %Y at %I:%M %p IST')}</p>
  </div>
  <div class="body">
    <div class="section-title">Question</div>
    <p>{question}</p>

    <div class="section-title">SQL Query</div>
    <pre style="background:#f5f5f5; padding:12px; border-radius:6px; font-size:12px;
                overflow-x:auto;">{sql}</pre>

    <div class="section-title">Results ({rows} rows)</div>
    {table_html}

    {answer_html}

    {'<div class="section-title">Key Insights</div>' + insights_html if insights_html else ''}

    {'<div class="section-title">Executive headline</div><p style="font-weight:600;">' + report.get("headline", "") + '</p>' if report.get("headline") else ''}

    {'<div class="section-title">Executive summary</div><p>' + report.get("executive_summary", "") + '</p>' if report.get("executive_summary") else ''}

    {'<div class="section-title">Recommendations</div>' + recs_html if recs_html else ''}
  </div>
  <div class="footer">
    Generated by Financial SQL Agent — Grandmaster BI Pipeline
  </div>
</div>
</body></html>"""


# ══════════════════════════════════════════════════════════════════════════════
# ANOMALY ALERT EMAIL
# ══════════════════════════════════════════════════════════════════════════════

def format_anomaly_alert_html(anomaly: dict) -> str:
    """Red/yellow/green severity-coded anomaly email."""
    severity = anomaly.get("severity", "MEDIUM")
    color = _severity_color(severity)
    badge = _severity_badge(severity)

    return f"""<!DOCTYPE html><html><head>{_STYLE}</head><body>
<div class="container">
  <div class="header" style="background: linear-gradient(135deg, {color}, {color}dd);">
    <h1>⚠️ Financial Anomaly Detected</h1>
    <p>{datetime.now().strftime('%B %d, %Y at %I:%M %p IST')}</p>
  </div>
  <div class="body">
    <p>{badge} <strong>{anomaly.get('type', 'Unknown Anomaly')}</strong></p>

    <div class="section-title">Description</div>
    <p>{anomaly.get('description', 'No description available.')}</p>

    <div class="section-title">Details</div>
    <div class="metric">Metric: {anomaly.get('metric', 'N/A')}</div>
    <div class="metric">Value: {anomaly.get('value', 'N/A')}</div>
    <div class="metric">Expected: {anomaly.get('expected', 'N/A')}</div>
    <div class="metric">Deviation: {anomaly.get('deviation', 'N/A')}</div>

    {'<div class="section-title">Recommended Action</div><p>' + anomaly.get('action', '') + '</p>' if anomaly.get('action') else ''}
  </div>
  <div class="footer">
    Financial SQL Agent — Anomaly Detection System
  </div>
</div>
</body></html>"""


# ══════════════════════════════════════════════════════════════════════════════
# FORECAST EMAIL
# ══════════════════════════════════════════════════════════════════════════════

def format_forecast_html(forecast_result: dict) -> str:
    """Forecast email with trend summary and key projections."""
    metric = forecast_result.get("metric", "financial").replace("_", " ").title()
    summary = forecast_result.get("summary", "No forecast summary available.")
    data = forecast_result.get("forecast_data", [])
    hist_points = forecast_result.get("historical_points", 0)

    # Show just the future projections (after historical data)
    future_data = data[hist_points:] if data else []

    table_html = ""
    if future_data:
        table_html = "<table>"
        table_html += "<tr><th>Period</th><th>Forecast</th><th>Lower Bound</th><th>Upper Bound</th></tr>"
        for row in future_data:
            table_html += (
                f"<tr>"
                f"<td>{row.get('ds', '')}</td>"
                f"<td>${row.get('yhat', 0):,.2f}</td>"
                f"<td>${row.get('yhat_lower', 0):,.2f}</td>"
                f"<td>${row.get('yhat_upper', 0):,.2f}</td>"
                f"</tr>"
            )
        table_html += "</table>"

    return f"""<!DOCTYPE html><html><head>{_STYLE}</head><body>
<div class="container">
  <div class="header" style="background: linear-gradient(135deg, #7C3AED, #5B21B6);">
    <h1>📊 {metric} Forecast</h1>
    <p>{datetime.now().strftime('%B %d, %Y at %I:%M %p IST')}</p>
  </div>
  <div class="body">
    <div class="section-title">Forecast Summary</div>
    <p>{summary}</p>

    <div class="metric">Historical Data Points: {hist_points}</div>
    <div class="metric">Projection Periods: {forecast_result.get('forecast_points', 12)}</div>

    {'<div class="section-title">Monthly Projections</div>' + table_html if table_html else ''}
  </div>
  <div class="footer">
    Generated by Financial SQL Agent — Prophet Forecasting Engine
  </div>
</div>
</body></html>"""


# ══════════════════════════════════════════════════════════════════════════════
# DAILY AGENT DIGEST
# ══════════════════════════════════════════════════════════════════════════════


def format_daily_digest_html(
    digest: dict,
    report_title: str = "Daily Agent Activity Digest",
) -> str:
    """HTML for end-of-day summary: SQL runs, forecasts, simulations, scheduler."""
    day = digest.get("date", "")
    total = digest.get("total_events", 0)
    by_type = digest.get("by_type", {})
    events = digest.get("events", [])

    type_badges = "".join(
        f'<span class="metric">{k}: {v}</span>' for k, v in sorted(by_type.items())
    )

    rows_html = ""
    if events:
        rows_html = "<table><tr><th>Time (UTC)</th><th>Type</th><th>Source</th><th>Title</th><th>OK</th></tr>"
        for e in events[-80:]:
            rows_html += (
                "<tr>"
                f"<td>{e.get('ts', '')[:19]}</td>"
                f"<td>{e.get('event_type', '')}</td>"
                f"<td>{e.get('source', '')}</td>"
                f"<td>{e.get('title', '')[:120]}</td>"
                f"<td>{'✓' if e.get('ok') else '✗'}</td>"
                "</tr>"
            )
        rows_html += "</table>"
    else:
        rows_html = "<p>No recorded activity for this day.</p>"

    return f"""<!DOCTYPE html><html><head>{_STYLE}</head><body>
<div class="container">
  <div class="header" style="background: linear-gradient(135deg, #0D9488, #0F766E);">
    <h1>📅 {report_title}</h1>
    <p>{day} · {total} events</p>
  </div>
  <div class="body">
    <div class="section-title">Summary by type</div>
    {type_badges or '<p>No events.</p>'}
    <div class="section-title">Timeline</div>
    {rows_html}
  </div>
  <div class="footer">
    Financial SQL Agent — automated daily status
  </div>
</div>
</body></html>"""

# ══════════════════════════════════════════════════════════════════════════════
# RE-ACT AGENT REPORT EMAIL
# ══════════════════════════════════════════════════════════════════════════════

def format_agent_report_html(report: dict, question: str, snap_id: str = "") -> str:
    """Produces the HTML body for the synthesized ReAct Agent run."""
    headline = report.get("headline", "Agent Report")
    summary = report.get("executive_summary", "")
    sources = report.get("sources", [])

    # Findings
    findings_html = ""
    for kf in report.get("key_findings", []):
        findings_html += f'<div class="insight" style="border-left-color: #0D9488;">{kf}</div>'

    # Recommendations
    recs_html = ""
    for rec in report.get("recommendations", []):
        recs_html += f'<div class="insight" style="border-left-color: #8B5CF6;">{rec}</div>'

    sources_ui = "".join(f'<span class="metric">{s}</span>' for s in sources)

    return f"""<!DOCTYPE html><html><head>{_STYLE}</head><body>
<div class="container">
  <div class="header" style="background: linear-gradient(135deg, #0f172a, #334155);">
    <h1>🤖 Agent Orchestrator Result</h1>
    <p>{datetime.now().strftime('%B %d, %Y at %I:%M %p IST')}</p>
  </div>
  <div class="body">
    <div class="section-title">Original Run</div>
    <p><i>{question}</i></p>

    <div class="section-title">Headline conclusion</div>
    <p style="font-size:18px; font-weight:700; color:#0f172a;">{headline}</p>

    <div class="section-title">Executive Summary</div>
    <p>{summary}</p>

    {'<div class="section-title">Key Findings</div>' + findings_html if findings_html else ''}

    {'<div class="section-title">Actionable Info</div>' + recs_html if recs_html else ''}

    <div class="section-title">Data Modules Utilized</div>
    {sources_ui if sources_ui else '<p>No specific sub-tools required.</p>'}
  </div>
  <div class="footer">
    Run ID: {snap_id} | Financial SQL Agent Orchestrator
  </div>
</div>
</body></html>"""
