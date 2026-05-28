"""
Central Configuration — Settings
==================================
Single source of truth for all environment-based settings.
Fixes the missing `from config import settings` used by auth_google.py
and all new modules (delivery, scheduler, forecasting, simulation).
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env from project root
_PROJECT_ROOT = Path(__file__).parent.parent
load_dotenv(dotenv_path=_PROJECT_ROOT / ".env", override=False)


class _Settings:
    """Lazy settings object — reads from environment variables."""

    # ── Project paths ─────────────────────────────────────────────────
    PROJECT_ROOT = str(_PROJECT_ROOT)

    # ── Ollama ────────────────────────────────────────────────────────
    OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
    OLLAMA_LLM_MODEL = os.getenv("OLLAMA_LLM_MODEL", "llama3.2:latest")
    # Optional: model for NL interpretation / BI reports (clearer prose). Empty = use OLLAMA_LLM_MODEL.
    OLLAMA_INTERPRET_MODEL = os.getenv("OLLAMA_INTERPRET_MODEL", "").strip()
    OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
    EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "768"))

    # ── Database ──────────────────────────────────────────────────────
    # Multi-DB support: set DATABASE_URL to connect to any SQLAlchemy-supported DB.
    # Examples:
    #   postgresql://user:pass@host:5432/dbname
    #   mysql+pymysql://user:pass@host:3306/dbname
    #   sqlite:///./data.db
    # When DATABASE_URL is empty (default), the pipeline uses DuckDB via DB_PATH.
    DATABASE_URL = os.getenv("DATABASE_URL", "")
    DB_PATH = os.getenv("DB_PATH", "./financial.duckdb")  # DuckDB fallback
    DB_TYPE = os.getenv("DB_TYPE", "duckdb")  # auto-detected when DATABASE_URL is set

    # ── Qdrant ────────────────────────────────────────────────────────
    QDRANT_PATH = os.getenv("QDRANT_PATH", "./qdrant_data")

    # ── Server ────────────────────────────────────────────────────────
    SERVER_HOST = os.getenv("SERVER_HOST", "0.0.0.0")
    SERVER_PORT = int(os.getenv("SERVER_PORT", "8000"))
    CORS_ORIGINS = os.getenv(
        "CORS_ORIGINS", "http://localhost:8000"
    ).split(",")

    # ── Safety ────────────────────────────────────────────────────────
    SQL_ROW_LIMIT = int(os.getenv("SQL_ROW_LIMIT", "1000"))
    ALLOWED_SQL_COMMANDS = os.getenv("ALLOWED_SQL_COMMANDS", "SELECT")
    SQL_MAX_RETRIES = int(os.getenv("SQL_MAX_RETRIES", "3"))

    # ── Snapshots ─────────────────────────────────────────────────────
    SNAPSHOT_DIR = os.getenv("SNAPSHOT_DIR", "./snapshots")

    # ── Semantic Cache ────────────────────────────────────────────────
    CACHE_SIMILARITY_THRESHOLD = float(
        os.getenv("CACHE_SIMILARITY_THRESHOLD", "0.97")
    )
    MAX_CACHE_SIZE = int(os.getenv("MAX_CACHE_SIZE", "500"))

    # ── Activity audit (JSONL) — /api/activity, daily digest email + Sheets ──
    AGENT_ACTIVITY_LOG = os.getenv("AGENT_ACTIVITY_LOG", "./agent_activity.jsonl")

    # ── Google OAuth / Integration ────────────────────────────────────
    SENDER_EMAIL = os.getenv("SENDER_EMAIL", "krishnahutrik.n@gmail.com")
    SPREADSHEET_ID = os.getenv(
        "SPREADSHEET_ID",
        "1OkXq8gvcd4etHeTri1qCHFFWDLrxjhQO4H_8STscr2A",
    )
    ALERT_RECIPIENTS = [
        r.strip()
        for r in os.getenv(
            "ALERT_RECIPIENTS", "harish.krishna@testaing.com"
        ).split(",")
        if r.strip()
    ]  # B6 fix — split comma-separated string into list

    TOKEN_PATH = os.getenv(
        "TOKEN_PATH", str(_PROJECT_ROOT / "token.json")
    )
    CREDENTIALS_PATH = os.getenv(
        "CREDENTIALS_PATH", str(_PROJECT_ROOT / "credentials.json")
    )

    GMAIL_SCOPES = [
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.readonly",
    ]
    SHEETS_SCOPES = [
        "https://www.googleapis.com/auth/spreadsheets",
    ]

    # Combined scopes for auth_google.py
    @property
    def ALL_SCOPES(self) -> list[str]:
        return list(set(self.GMAIL_SCOPES + self.SHEETS_SCOPES))

    # ── Prophet Forecasting ───────────────────────────────────────────
    PROPHET_PERIODS = int(os.getenv("PROPHET_PERIODS", "12"))
    PROPHET_FREQUENCY = os.getenv("PROPHET_FREQUENCY", "MS")  # Month Start

    # ── Scheduler ─────────────────────────────────────────────────────
    SCHEDULER_TIMEZONE = os.getenv("SCHEDULER_TIMEZONE", "Asia/Kolkata")
    SCHEDULER_ENABLED = os.getenv("SCHEDULER_ENABLED", "true").lower() == "true"

    # ── MESA Simulation ───────────────────────────────────────────────
    MESA_DEFAULT_MONTHS = int(os.getenv("MESA_DEFAULT_MONTHS", "12"))

    # ── Parallel Pipeline Execution ──────────────────────────────────
    # Set to false on single-GPU setups to avoid Ollama GPU contention
    # causing timeouts.  When false, plan wave steps execute sequentially.
    PARALLEL_PIPELINE_ENABLED = os.getenv(
        "PARALLEL_PIPELINE_ENABLED", "false"
    ).lower() == "true"

    # ── ReAct Orchestration Agent ────────────────────────────────────
    # Maximum number of THOUGHT+ACTION steps before the loop is forced
    # to synthesize. Each step = one LLM plan call + one tool execution.
    AGENT_MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "8"))

    # Maximum seconds to wait for a SINGLE tool call (SQL pipeline,
    # Prophet, or MESA).
    # Local Ollama reality check (qwen3:8b, RTX-class GPU or CPU):
    #   - SQL pipeline (13 nodes): embeddings + SQL gen + interpret + report ≈ 120-180s
    #   - Prophet forecast: data fetch + fit + summary LLM call ≈ 30-60s
    #   - MESA simulation: pure Python, no LLM calls ≈ 5-15s
    # The full 13-node pipeline consistently takes ~157s on typical hardware.
    # Setting this below 180s risks killing the pipeline mid-run even when
    # it would have succeeded.  210s provides ~30% headroom.
    AGENT_TOOL_TIMEOUT_SECONDS = int(os.getenv("AGENT_TOOL_TIMEOUT_SECONDS", "210"))

    # Hard wall-clock ceiling for the ENTIRE ReAct loop across all steps.
    AGENT_TOTAL_TIMEOUT_SECONDS = int(os.getenv("AGENT_TOTAL_TIMEOUT_SECONDS", "600"))

    # ── Multi-Model Routing (v4) ─────────────────────────────────────
    # Different LLM models for different cognitive roles.
    # Planner needs stronger reasoning; executor/critic can be lighter.
    PLANNER_MODEL = os.getenv("PLANNER_MODEL", "qwen3:14b")
    EXECUTOR_MODEL = os.getenv("EXECUTOR_MODEL", "qwen3:8b")
    CRITIC_MODEL = os.getenv("CRITIC_MODEL", "qwen3:8b")

    # ── Human-in-the-Loop Gate (v4) ──────────────────────────────────
    # Dollar threshold: if tool output references amounts above this,
    # the agent pauses and emits a HITL confirmation event via SSE.
    HITL_AMOUNT_THRESHOLD = float(os.getenv("HITL_AMOUNT_THRESHOLD", "1000000"))
    HITL_ENABLED = os.getenv("HITL_ENABLED", "true").lower() == "true"

    # ── External Data Sources (v4) ────────────────────────────────────
    WIKIPEDIA_API_URL = os.getenv(
        "WIKIPEDIA_API_URL",
        "https://en.wikipedia.org/api/rest_v1/page/summary",
    )
    WIKIDATA_SPARQL_URL = os.getenv(
        "WIKIDATA_SPARQL_URL",
        "https://query.wikidata.org/sparql",
    )

    # ── Query Classifier Thresholds (v4) ─────────────────────────────
    # Queries with estimated steps <= this go through fast ReAct path.
    SIMPLE_QUERY_MAX_STEPS = int(os.getenv("SIMPLE_QUERY_MAX_STEPS", "2"))


# Singleton
settings = _Settings()

