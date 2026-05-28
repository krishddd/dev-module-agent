"""
Forecast Intent Detector
=========================
Detects whether a user question is forward-looking (needs Prophet)
or backward-looking (needs SQL).

"What is expected revenue next quarter?" → forecast
"What was revenue last quarter?"         → SQL
"""
import re
from typing import Optional


# ── Forward-looking keywords ──────────────────────────────────────────────────
# Ordered by specificity (multi-word first, then single-word)

FORECAST_PHRASES = [
    # Multi-word phrases (check first — higher precision)
    "next quarter", "next month", "next year", "next week",
    "coming quarter", "coming month", "coming year",
    "by end of year", "by year end", "year-end projection",
    "going forward", "looking ahead", "looking forward",
    "12 month outlook", "12-month outlook",
    "what will", "how much will", "what would",
    "will be", "going to be", "expected to",
    "run rate", "forward projection", "trend forward",
    "how will", "where will", "when will",
    # Modal-verb forward-looking phrases
    "may happen", "might happen", "could happen",
    "may reach", "might reach", "could reach",
    "may grow", "might grow", "could grow",
    "may increase", "might increase", "could increase",
    "may decrease", "might decrease", "could decrease",
    "may change", "might change", "could change",
    "may impact", "might impact", "could impact",
]

FORECAST_KEYWORDS = [
    # Single-word triggers (all use word-boundary matching)
    "forecast", "predict", "prediction",
    "project", "projects", "projection", "projected",   # "project our cash flow"
    "expected", "estimate", "estimated", "anticipate", "anticipated",
    "outlook", "future", "upcoming", "prospective",
    "extrapolate", "extrapolation",
]

# ── Negative signals — indicate backward-looking questions ────────────────────
# BUG FIX: month names are matched with word boundaries + year digits to avoid
# matching "may" as a verb ("what may happen next year" should still forecast).
# "how many" / "show me" removed — they can prefix forward-looking requests.
# "was" / "were" / "did" removed — too broad; "what was the forecast" is fine.
_HISTORICAL_PHRASES = [
    "last quarter", "last month", "last year", "last week",
    "previous quarter", "previous month", "previous year",
    "year to date", "year-to-date", "ytd",
    "how much did", "how many were",
    "q1 20", "q2 20", "q3 20", "q4 20",   # e.g., "Q1 2025"
]

# Month names only match when adjacent to a 4-digit year or a day number,
# e.g. "May 2024" or "15 May" — not the verb "may" in "what may happen"
_MONTH_YEAR_PATTERN = re.compile(
    r"\b(january|february|march|april|may|june|july|august|"
    r"september|october|november|december)\s+\d{4}\b"
    r"|\b\d{1,2}\s+(january|february|march|april|may|june|july|august|"
    r"september|october|november|december)\b",
    re.IGNORECASE,
)

# Year-in-context patterns: "in 2024", "in 2023" etc.
_YEAR_MENTION_PATTERN = re.compile(r"\bin\s+20[012]\d\b")

# "between X and Y" / "from X to Y" date range patterns
_DATE_RANGE_PATTERN = re.compile(
    r"\bbetween\b.{0,40}(and|to)\b"
    r"|\bfrom\s+\w.{0,30}\bto\b",
    re.IGNORECASE,
)


def is_forecast_question(question: str) -> bool:
    """
    Determine if a question requires Prophet forecasting vs SQL.

    Uses a balanced scoring approach so hybrid questions (e.g. "last year …
    projected for the next 6 months") are correctly treated as forecast queries
    rather than being dropped by an early historical-phrase short-circuit.

    Logic:
      1. Accumulate historical-signal count (each matched phrase/pattern adds 1).
      2. Accumulate forecast-signal count (each matched phrase/keyword adds 1).
      3. If forecast signals are present AND they are not outnumbered by
         historical signals → route to Prophet.
      4. Pure historical (no forecast signals) → route to SQL.

    Args:
        question: Natural-language question from the user.

    Returns:
        True if the question should be routed to Prophet forecasting.
    """
    q_lower = question.lower().strip()

    # ── Accumulate historical signals ─────────────────────────────────────────
    historical_score = 0
    for phrase in _HISTORICAL_PHRASES:
        if phrase in q_lower:
            historical_score += 1
    if _MONTH_YEAR_PATTERN.search(q_lower):
        historical_score += 1
    if _YEAR_MENTION_PATTERN.search(q_lower):
        historical_score += 1
    if _DATE_RANGE_PATTERN.search(q_lower):
        historical_score += 1

    # ── Accumulate forecast signals ────────────────────────────────────────────
    forecast_score = 0
    for phrase in FORECAST_PHRASES:
        if phrase in q_lower:
            forecast_score += 1  # each matching phrase counts

    for keyword in FORECAST_KEYWORDS:
        if re.search(rf"\b{re.escape(keyword)}\b", q_lower):
            forecast_score += 1

    # ── Decision ───────────────────────────────────────────────────────────────
    if forecast_score == 0:
        return False                          # no forward-looking signal at all
    if historical_score == 0:
        return True                           # purely forward-looking

    # Hybrid (both signals present): forecast wins if it has at least as many
    # signals as history — this routes "last year … projected next 6 months"
    # to Prophet so the forward part is fulfilled.
    return forecast_score >= historical_score


def detect_forecast_metric(question: str, available_metrics: list = None) -> Optional[str]:
    """
    Extract which financial metric the user wants to forecast.

    Args:
        question:          Natural-language question.
        available_metrics: Optional list of metric names from the domain profile.
                           When provided, the best matching metric is returned
                           instead of the hardcoded key set.

    Returns:
        A metric key string (for _EXTRACTION_QUERIES or profile.time_series_metrics).
    """
    q_lower = question.lower()

    # ── If profile metrics available, match against them directly ────────────
    if available_metrics:
        # Score each profile metric by how many of its name tokens appear in the question
        best_metric = None
        best_score = 0
        for metric in available_metrics:
            tokens = re.findall(r"[a-z]{3,}", metric.lower())
            score = sum(1 for t in tokens if re.search(rf"\b{re.escape(t)}\b", q_lower))
            if score > best_score:
                best_score = score
                best_metric = metric
        if best_metric and best_score > 0:
            return best_metric

    # ── Fallback to hardcoded financial metric patterns ───────────────────────
    # BUG FIX: use word-boundary matching to prevent "ar" matching "forecast",
    # "margin" matching "marginal", etc.
    metric_patterns = {
        "revenue": [
            r"\brevenue\b", r"\bsales\b", r"\bincome\b", r"\bearnings\b",
            r"\btop.?line\b",
        ],
        "ar_collections": [
            r"\baccounts\s+receivable\b", r"\breceivable\b",
            r"\bcollection\b", r"\bcollections\b",
        ],
        "ap_payments": [
            r"\baccounts\s+payable\b", r"\bpayable\b",
            r"\bap\b", r"\bvendor\s+payment\b",
        ],
        "expenses": [
            r"\bexpense\b", r"\bexpenses\b", r"\bcost\b", r"\bspending\b",
            r"\bexpenditure\b", r"\bopex\b", r"\boperating\s+expense\b",
        ],
        "cash_flow": [
            r"\bcash\s+flow\b", r"\bcash\s+position\b",
            r"\bliquidity\b", r"\bbank\s+balance\b", r"\bcash\b",
        ],
        "profit": [
            r"\bprofit\b", r"\bnet\s+income\b", r"\bbottom.?line\b",
            r"\bmargin\b", r"\bebitda\b",
        ],
    }

    for metric, patterns in metric_patterns.items():
        for pattern in patterns:
            if re.search(pattern, q_lower):
                return metric

    # Default to revenue
    return "revenue"
