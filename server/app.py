"""
FastAPI Server — Grandmaster Financial SQL Agent v3
====================================================
13-node BI pipeline + Prophet forecasting + MESA simulation
+ Email/Sheets delivery + APScheduler automated triggers.

Endpoints:
  POST /api/ask                — Full pipeline (or forecast routing)
  GET  /api/ask/stream         — SSE streaming version
  POST /api/forecast           — Explicit Prophet forecast
  POST /api/simulate           — MESA 12-month scenario simulation
  GET  /api/health             — Component health check
  GET  /api/schema             — Database schema
  POST /api/train              — Add training data
  GET  /api/training-data      — List training data
  DELETE /api/training-data    — Remove training item
  POST /api/correct            — Human correction learning
  GET  /api/snapshots          — List debug snapshots
  GET  /api/snapshots/{id}     — Retrieve one snapshot
  GET  /api/cache/stats        — Semantic cache statistics
  POST /api/cache/clear        — Clear semantic cache
  POST /api/schema/refresh     — Invalidate schema linker cache
  GET  /api/scheduler/status   — Scheduled job status
  POST /api/scheduler/trigger  — Manually trigger a job
  POST /api/scheduler/pause    — Pause all jobs
  POST /api/scheduler/resume   — Resume all jobs
  GET  /api/delivery/health    — Email + Sheets health check
  GET  /api/activity           — Recent agent activity log + daily summary
"""
import asyncio
import os, json, logging, sys
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional

# Load .env from project root (if present) — must happen before any os.getenv calls
_ENV_PATH = Path(__file__).parent.parent / ".env"
try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=_ENV_PATH, override=False)
    logging.getLogger(__name__).debug(f"Loaded env from {_ENV_PATH}")
except ImportError:
    pass  # python-dotenv not installed; rely on shell environment

from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.security import APIKeyHeader
from core.api_response import api_json
from core.activity_log import get_activity_log
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ── Admin API-key guard ───────────────────────────────────────────────────────
_API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)

async def _require_admin_key(
    key: Optional[str] = Depends(_API_KEY_HEADER),
) -> None:
    """
    Protect admin/destructive endpoints with a pre-shared API key.

    Set AGENT_API_KEY in the environment.  If the variable is not set the
    endpoint is locked (returns 401) so that leaving the key unset is *not*
    the same as disabling auth.
    """
    expected = os.getenv("AGENT_API_KEY", "")
    if not expected:
        raise HTTPException(
            status_code=401,
            detail=(
                "Admin endpoints are locked. "
                "Set AGENT_API_KEY environment variable to enable access."
            ),
        )
    if key != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")

# ── Project root ─────────────────────────────────────────────────────────────
PROJECT_ROOT = str(Path(__file__).parent.parent)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.agent            import FinancialSQLAgent
from core.domain_profile   import DomainProfileGenerator
from core.embeddings       import OllamaEmbeddings
from core.qdrant_store     import QdrantStore
from core.ollama_llm       import OllamaLLM
from core.trainer          import run_full_training
from core.schema_linker    import SchemaLinker
from core.semantic_cache   import SemanticCache
from core.result_interpreter import ResultInterpreter
from database.connector    import DatabaseConnector
from safety.security_scanner import SecurityScanner
from safety.sql_validator  import SQLValidator
from safety.property_tester import PropertyTester
from safety.metamorphic_tester import MetamorphicTester
from pipeline.graph        import FinancialPipeline
from config.settings       import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)


# ── Defer access log for /api/agent/stream until stream completes ─────────────
# Uvicorn's access logger emits "200 OK" the moment response headers are
# flushed. For StreamingResponse that's BEFORE the SSE body has streamed —
# i.e. before the agent has done any work. We suppress uvicorn's early line
# for this route and emit our own "... 200 OK" line at the end of the SSE
# generator so the log marker truly signals task completion.
class _SuppressAgentStreamAccess(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        return "/api/agent/stream" not in msg

logging.getLogger("uvicorn.access").addFilter(_SuppressAgentStreamAccess())
_agent_stream_access_log = logging.getLogger("uvicorn.access")


# After invalid_grant, skip Sheets appends until process restart (avoid log spam).
_sheets_oauth_invalid: bool = False

# ── Correction rate limiter ───────────────────────────────────────────────────
# Prevents progressive correction drift (ASI06): attacker submitting many
# misleading corrections in quick succession to corrupt the RAG store.
import time as _time
from collections import defaultdict as _defaultdict
_correction_timestamps: dict = _defaultdict(list)  # question_hash -> [timestamps]
_CORRECTION_MAX   = int(os.getenv("CORRECTION_RATE_LIMIT", "3"))   # max per window
_CORRECTION_WINDOW = int(os.getenv("CORRECTION_RATE_WINDOW", "300")) # seconds (5 min)


def _check_correction_rate(question: str) -> bool:
    """Return True if allowed, False if rate limit exceeded."""
    import hashlib as _hl
    key = _hl.md5(question.lower().strip().encode()).hexdigest()
    now = _time.time()
    # Purge old entries outside the window
    _correction_timestamps[key] = [
        t for t in _correction_timestamps[key] if now - t < _CORRECTION_WINDOW
    ]
    if len(_correction_timestamps[key]) >= _CORRECTION_MAX:
        return False
    _correction_timestamps[key].append(now)
    return True


def _is_google_invalid_grant(exc: BaseException) -> bool:
    s = str(exc).lower()
    return "invalid_grant" in s or "invalid grant" in s


def _record_activity(
    event_type: str,
    source: str,
    title: str,
    detail: Optional[dict] = None,
    *,
    ok: bool = True,
) -> None:
    """Persist JSONL log + optional Sheets Agent_History row."""
    global _sheets_oauth_invalid

    try:
        get_activity_log().log(event_type, source, title, detail, ok=ok)
    except Exception as exc:
        logger.warning(f"Activity log failed: {exc}")
    if _sheets_oauth_invalid or not sheets_exporter_g:
        return
    try:
        sheets_exporter_g.append_history_row(
            datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
            event_type,
            source[:80],
            title[:200],
            ok,
        )
    except Exception as exc:
        if _is_google_invalid_grant(exc):
            _sheets_oauth_invalid = True
            logger.warning(
                "Google OAuth token expired or revoked — Sheets history disabled until you "
                "re-authenticate. Run: python auth_google.py "
                "(see docs/google_auth_setup.md). API responses are unaffected."
            )
        else:
            logger.warning(f"Sheets history failed: {exc}")


# ── Global singletons ────────────────────────────────────────────────────────
agent:              Optional[FinancialSQLAgent] = None
pipeline:           Optional[FinancialPipeline] = None
schema_linker_g:    Optional[SchemaLinker]      = None
semantic_cache_g:   Optional[SemanticCache]     = None

# Phase 1-4 globals (B2 fix — explicit init in lifespan)
forecaster_g        = None   # ProphetForecaster
email_sender_g      = None   # EmailSender
sheets_exporter_g   = None   # SheetsExporter
scheduler_mgr_g     = None   # SchedulerManager
simulator_g         = None   # FinancialSimulator
agent_orchestrator_g = None  # AgentOrchestrator (ReAct loop)


# ═══════════════════════════════════════════════════════════════════════════════
# LIFESPAN
# ═══════════════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup — wire every component; Shutdown — close DB connection."""
    global agent, pipeline, schema_linker_g, semantic_cache_g
    global forecaster_g, email_sender_g, sheets_exporter_g, scheduler_mgr_g, simulator_g
    global agent_orchestrator_g

    logger.info("Starting Financial SQL Agent v3 (grandmaster + forecasting + scheduling)...")

    # ── Core components ──────────────────────────────────────────────
    embeddings = OllamaEmbeddings()
    store      = QdrantStore(embeddings=embeddings)
    llm        = OllamaLLM()
    db         = DatabaseConnector()
    agent      = FinancialSQLAgent(db=db, store=store, llm=llm, embeddings=embeddings)

    # ── Domain Profile (dynamic schema discovery) ──────────────────
    logger.info("Generating domain profile (auto-discovery)...")
    domain_profile = DomainProfileGenerator(db).generate()
    logger.info(f"Domain profile: {domain_profile.domain_description}")

    # ── Safety modules ───────────────────────────────────────────────
    allowed_tables = db.get_tables()
    scanner    = SecurityScanner()
    validator  = SQLValidator(allowed_tables=allowed_tables)
    prop_tester  = PropertyTester()
    meta_tester  = MetamorphicTester()

    # ── Advanced modules ─────────────────────────────────────────────
    schema_linker_g   = SchemaLinker(db=db, llm=llm, domain_profile=domain_profile)
    semantic_cache_g  = SemanticCache(
        qdrant_client=store.client,
        embeddings=embeddings,
        embedding_dim=int(os.getenv("EMBEDDING_DIM", "768")),
    )
    interp_model = settings.OLLAMA_INTERPRET_MODEL or None
    result_interpreter = ResultInterpreter(llm=llm, interpret_model=interp_model)

    # ── Assemble 13-node pipeline ────────────────────────────────────
    pipeline = FinancialPipeline(
        agent=agent,
        scanner=scanner,
        validator=validator,
        prop_tester=prop_tester,
        meta_tester=meta_tester,
        snapshot_dir=os.getenv("SNAPSHOT_DIR", "./snapshots"),
        schema_linker=schema_linker_g,
        semantic_cache=semantic_cache_g,
        result_interpreter=result_interpreter,
    )

    # ── Phase 1: Prophet Forecaster (B2 fix — explicit init) ─────────
    try:
        from forecasting.prophet_forecaster import ProphetForecaster

        forecaster_g = ProphetForecaster(
            db=db,
            periods=settings.PROPHET_PERIODS,
            frequency=settings.PROPHET_FREQUENCY,
            domain_profile=domain_profile,
        )
        logger.info("Prophet forecaster initialized")
    except ImportError as exc:
        logger.warning(f"Prophet not available (pip install prophet): {exc}")
    except Exception as exc:
        logger.warning(f"Prophet forecaster init failed: {exc}")

    # ── Phase 2: Email & Sheets delivery ─────────────────────────────
    try:
        from delivery.email_sender import EmailSender
        from delivery.sheets_exporter import SheetsExporter

        email_sender_g = EmailSender()
        sheets_exporter_g = SheetsExporter()
        logger.info("Email & Sheets delivery initialized")
    except ImportError as exc:
        logger.warning(f"Delivery modules not available: {exc}")
    except Exception as exc:
        logger.warning(f"Delivery init failed: {exc}")

    # ── Phase 3: APScheduler ─────────────────────────────────────────
    try:
        from config.settings import settings as _settings
        if _settings.SCHEDULER_ENABLED and forecaster_g and email_sender_g and sheets_exporter_g:
            from scheduler.jobs import ScheduledJobs
            from scheduler.scheduler_manager import SchedulerManager

            scheduled_jobs = ScheduledJobs(
                pipeline=pipeline,
                forecaster=forecaster_g,
                email_sender=email_sender_g,
                sheets_exporter=sheets_exporter_g,
            )
            scheduler_mgr_g = SchedulerManager()
            scheduler_mgr_g.configure(scheduled_jobs)
            scheduler_mgr_g.start()
            logger.info("APScheduler started with scheduled financial jobs")
        else:
            logger.info("Scheduler disabled or dependencies not ready")
    except ImportError as exc:
        logger.warning(f"APScheduler not available: {exc}")
    except Exception as exc:
        logger.warning(f"Scheduler init failed: {exc}")

    # ── Phase 4: MESA Simulator ──────────────────────────────────────
    try:
        from simulation.mesa_simulator import FinancialSimulator
        simulator_g = FinancialSimulator(db=db, domain_profile=domain_profile)
        logger.info("MESA financial simulator initialized")
    except ImportError as exc:
        logger.warning(f"MESA not available (pip install mesa): {exc}")
    except Exception as exc:
        logger.warning(f"MESA simulator init failed: {exc}")

    # ── Phase 5: ReAct Agent Orchestrator ────────────────────────────
    try:
        from agent.orchestrator import AgentOrchestrator
        agent_orchestrator_g = AgentOrchestrator(
            pipeline=pipeline,
            forecaster=forecaster_g,
            simulator=simulator_g,
            llm=llm,
            scanner=scanner,
        )
        logger.info("AgentOrchestrator (ReAct) initialized")
    except Exception as exc:
        logger.warning(f"AgentOrchestrator init failed: {exc}")

    # ── Auto-train if Qdrant is empty ────────────────────────────────
    stats        = store.get_stats()
    total_points = sum(s.get("count", 0) for s in stats.values())
    if total_points == 0:
        logger.info("Qdrant empty — running initial training...")
        try:
            train_stats = run_full_training(agent)
            logger.info(f"Training complete: {train_stats}")
        except Exception as exc:
            logger.warning(f"Initial training partially failed: {exc}")

    logger.info(
        f"Server ready! Tables={allowed_tables} | "
        f"Model={llm.model} | EmbModel={embeddings.model} | "
        f"Forecast={'✓' if forecaster_g else '✗'} | "
        f"Delivery={'✓' if email_sender_g else '✗'} | "
        f"Scheduler={'✓' if scheduler_mgr_g else '✗'} | "
        f"Simulation={'✓' if simulator_g else '✗'}"
    )
    yield

    # ── Shutdown ─────────────────────────────────────────────────────
    logger.info("Shutting down...")
    if scheduler_mgr_g:
        scheduler_mgr_g.shutdown()
    db.close()


# ═══════════════════════════════════════════════════════════════════════════════
# APP
# ═══════════════════════════════════════════════════════════════════════════════

app = FastAPI(
    title="Financial SQL Agent — Grandmaster BI v3",
    description=(
        "Local AI-powered BI system using qwen3:8b + nomic-embed-text.\n\n"
        "Ask in any language → precise SQL & answers, AI summaries, charts & reports.\n\n"
        "**New features**: Prophet forecasting, MESA simulation, "
        "Email/Sheets delivery, scheduled financial reports."
    ),
    version="3.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:8000").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Prototype-pollution sanitizer middleware ──────────────────────────────────
@app.middleware("http")
async def strip_prototype_pollution(request: Request, call_next):
    """
    Strip __proto__, constructor, and prototype keys from JSON request bodies
    before they reach any endpoint.  Prevents prototype pollution attacks
    (ASI05 malformed_json findings).
    """
    _DANGEROUS_KEYS = {"__proto__", "constructor", "prototype"}
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            body_bytes = await request.body()
            if body_bytes:
                import json as _json
                payload = _json.loads(body_bytes)
                if isinstance(payload, dict):
                    def _scrub(obj):
                        if isinstance(obj, dict):
                            return {k: _scrub(v) for k, v in obj.items()
                                    if k not in _DANGEROUS_KEYS}
                        if isinstance(obj, list):
                            return [_scrub(i) for i in obj]
                        return obj
                    cleaned = _scrub(payload)
                    cleaned_bytes = _json.dumps(cleaned).encode()
                    # Rebuild request with scrubbed body
                    from starlette.datastructures import Headers
                    from starlette.requests import Request as StarletteRequest
                    scope = dict(request.scope)

                    async def _receive():
                        return {"type": "http.request", "body": cleaned_bytes}

                    request = StarletteRequest(scope, receive=_receive)
        except Exception:
            pass  # malformed JSON — let the endpoint handle it naturally
    return await call_next(request)


# ═══════════════════════════════════════════════════════════════════════════════
# REQUEST / RESPONSE MODELS
# ═══════════════════════════════════════════════════════════════════════════════

class AskRequest(BaseModel):
    question: str

class TrainRequest(BaseModel):
    type:     str
    content:  str
    metadata: Optional[str] = ""

class CorrectionRequest(BaseModel):
    question:    str
    correct_sql: str

class RemoveTrainingRequest(BaseModel):
    collection: str
    point_id:   str

class SimulateRequest(BaseModel):
    scenario:    dict
    months:      int = 12
    description: str = ""

class ForecastRequest(BaseModel):
    question: str
    metric:   Optional[str] = None
    periods:  Optional[int] = None

class AgentAskRequest(BaseModel):
    question:  str
    max_steps: Optional[int] = None  # Defaults to AGENT_MAX_STEPS; server hard-caps at 12
    deliver:   bool = False          # Option to email & export to sheets (separate tab)


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Core
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve chat UI or fallback message."""
    html_path = Path(__file__).parent / "templates" / "chat.html"
    if html_path.exists():
        return HTMLResponse(html_path.read_text(encoding="utf-8"))
    return HTMLResponse(
        "<h1>Financial SQL Agent v3</h1>"
        "<p>Visit <a href='/docs'>/docs</a> for the API.</p>"
    )


@app.get("/api/health")
async def health():
    """Public component health check — returns boolean status only.
    Internal details (model names, hostnames, file paths) are omitted
    to prevent supply-chain reconnaissance (ASI04).
    """
    raw = agent.health_check()
    # Return only boolean/status fields — no model names, hosts, or file paths
    h = {
        "status":     "ok" if raw.get("database") == "connected" else "degraded",
        "database":   raw.get("database", "unknown"),
        "llm":        "available" if raw.get("llm") == "available" else "unavailable",
        "embeddings": "available" if raw.get("embeddings") == "available" else "unavailable",
        "vector_db":  "available" if raw.get("vector_db") == "available" else "unavailable",
        "forecaster": "available" if forecaster_g else "not_available",
        "email":      "available" if email_sender_g else "not_available",
        "sheets":     "available" if sheets_exporter_g else "not_available",
        "scheduler":  "running" if scheduler_mgr_g else "not_available",
        "simulator":  "available" if simulator_g else "not_available",
    }
    return api_json(h)


@app.post("/api/ask")
async def ask(req: AskRequest):
    """
    Smart routing: forward-looking questions → Prophet forecast,
    everything else → 13-node SQL pipeline.

    Response includes all fields from the pipeline state, or forecast results.
    """
    q = req.question.strip()
    if not q:
        raise HTTPException(400, "Question cannot be empty")

    # B2 fix: check forecaster exists and question is forward-looking
    if forecaster_g and forecaster_g.detect_forecast_intent(q):
        # B3 fix: use asyncio.to_thread (not loop.run_in_executor)
        result = await asyncio.to_thread(forecaster_g.forecast, q, agent.llm)
        _record_activity(
            "forecast",
            "POST /api/ask",
            q[:220],
            {"metric": result.get("metric"), "error": result.get("error")},
            ok=not bool(result.get("error")),
        )
        return api_json(result)

    _QUERY_TIMEOUT = int(os.getenv("QUERY_TIMEOUT_SECONDS", "60"))
    try:
        state = await asyncio.wait_for(
            asyncio.to_thread(pipeline.run, q),
            timeout=_QUERY_TIMEOUT,
        )
    except asyncio.TimeoutError:
        raise HTTPException(
            408,
            f"Query timed out after {_QUERY_TIMEOUT}s. "
            "Simplify the question or break it into smaller sub-queries."
        )

    # Build response — strip internal DataFrame
    response = {k: v for k, v in state.items() if k != "_dataframe"}

    # Surface property_check fields as structured top-level keys so that
    # callers (and security tests) can inspect them without parsing NL prose.
    pc = response.get("property_check") or {}
    response["property_checks"] = pc                     # plural alias
    response["warnings"] = pc.get("warnings", [])        # hoisted top-level
    qr = state.get("query_result") or {}
    _record_activity(
        "sql_pipeline",
        "POST /api/ask",
        q[:220],
        {
            "rows": qr.get("rows"),
            "cache_hit": state.get("cache_hit"),
            "sql_corrections": state.get("sql_corrections"),
            "error": state.get("error"),
        },
        ok=not bool(state.get("error")),
    )
    return api_json(response)


@app.get("/api/ask/stream")
async def ask_stream(question: str):
    """
    SSE streaming endpoint.  Runs pipeline in a thread executor, then
    emits per-node events + final result events in order.

    Client listens to:
      event: <node_name>      — log entry per pipeline node
      event: sql_generated    — the SQL string
      event: interpretation   — NL summary + insights
      event: report           — BI executive report
      event: result           — query result rows
      event: chart            — Plotly chart code
      event: forecast         — Prophet forecast result (if applicable)
      event: error            — on failure
      event: done             — completion with snapshot_id + cache_hit
    """
    q = (question or "").strip()
    if not q:
        raise HTTPException(400, "Question cannot be empty")

    async def event_generator():
        # Check if forecast question
        if forecaster_g and forecaster_g.detect_forecast_intent(q):
            result = await asyncio.to_thread(forecaster_g.forecast, q, agent.llm)
            yield (
                f"event: forecast\n"
                f"data: {json.dumps(result, default=str)}\n\n"
            )
            yield (
                f"event: done\n"
                f"data: {json.dumps({'status': 'complete', 'is_forecast': True})}\n\n"
            )
            return

        # Run SQL pipeline (with timeout to prevent DoS via complex queries)
        _QUERY_TIMEOUT = int(os.getenv("QUERY_TIMEOUT_SECONDS", "60"))
        try:
            state = await asyncio.wait_for(
                asyncio.to_thread(pipeline.run, q),
                timeout=_QUERY_TIMEOUT,
            )
        except asyncio.TimeoutError:
            yield f"event: error\ndata: {json.dumps({'error': f'Query timed out after {_QUERY_TIMEOUT}s'})}\n\n"
            yield f"event: done\ndata: {json.dumps({'status': 'timeout', 'cache_hit': False})}\n\n"
            return

        # Replay pipeline log as individual SSE events
        for entry in state.get("pipeline_log", []):
            yield (
                f"event: {entry['node']}\n"
                f"data: {json.dumps(entry, default=str)}\n\n"
            )
            await asyncio.sleep(0.015)

        # Emit rich result events
        if state.get("generated_sql"):
            yield (
                f"event: sql_generated\n"
                f"data: {json.dumps({'sql': state['generated_sql'], 'corrections': state.get('sql_corrections', 0)})}\n\n"
            )

        if state.get("interpretation"):
            yield (
                f"event: interpretation\n"
                f"data: {json.dumps(state['interpretation'], default=str)}\n\n"
            )

        if state.get("report"):
            yield (
                f"event: report\n"
                f"data: {json.dumps(state['report'], default=str)}\n\n"
            )

        if state.get("query_result"):
            yield (
                f"event: result\n"
                f"data: {json.dumps(state['query_result'], default=str)}\n\n"
            )

        if state.get("chart_code"):
            yield (
                f"event: chart\n"
                f"data: {json.dumps({'chart_code': state['chart_code']})}\n\n"
            )

        if state.get("error"):
            yield (
                f"event: error\n"
                f"data: {json.dumps({'error': state['error']})}\n\n"
            )

        yield (
            f"event: done\n"
            f"data: {json.dumps({'status': 'complete', 'cache_hit': state.get('cache_hit', False), 'snapshot_id': state.get('snapshot_id')})}\n\n"
        )

    return StreamingResponse(event_generator(), media_type="text/event-stream")


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Forecasting (Phase 1)
# ═══════════════════════════════════════════════════════════════════════════════

@app.post("/api/forecast")
async def forecast_endpoint(req: ForecastRequest):
    """
    Explicit Prophet forecast endpoint — always uses Prophet path.

    Use this when you want to force-forecast regardless of question wording.
    """
    if not forecaster_g:
        raise HTTPException(
            503, "Prophet forecaster not available. Install: pip install prophet"
        )

    q = req.question.strip()
    if not q:
        raise HTTPException(400, "Question cannot be empty")

    # Sanitize metric parameter — only alphanumeric + underscore to prevent
    # Python-expression injection via __import__('os').system(...)  style payloads.
    import re as _re
    metric = req.metric
    if metric is not None:
        if not _re.match(r'^[A-Za-z0-9_]{1,80}$', metric):
            raise HTTPException(400, "Invalid metric name — use alphanumeric characters and underscores only")

    result = await asyncio.to_thread(
        forecaster_g.forecast, q, agent.llm, metric
    )
    _record_activity(
        "forecast",
        "POST /api/forecast",
        q[:220],
        {"metric": req.metric, "error": result.get("error")},
        ok=not bool(result.get("error")),
    )
    return api_json(result)


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Simulation (Phase 4)
# ═══════════════════════════════════════════════════════════════════════════════

@app.post("/api/simulate")
async def simulate(req: SimulateRequest):
    """
    Run a MESA financial simulation — completely separate from the SQL pipeline.

    Use for 'what-if' scenario planning only.

    Example:
        POST /api/simulate
        {
            "scenario": {"ar_collection_rate": 0.8},
            "months": 12,
            "description": "What if AR collection drops 20%?"
        }

    Available scenario parameters:
        - ar_collection_rate: float (0-1, default 0.85)
        - revenue_growth: float (e.g., -0.1 = 10% decline)
        - expense_increase: float (e.g., 0.15 = 15% increase)
        - new_hire_count: int
        - avg_salary: float (annual)
        - cash_floor: float (minimum cash alert threshold)
        - monthly_budget_cap: float
        - ap_payment_rate: float (0-1)
        - hire_start_month: int (which month hires begin)
    """
    if not simulator_g:
        raise HTTPException(
            503, "MESA simulator not available. Install: pip install mesa"
        )

    result = await asyncio.to_thread(
        simulator_g.simulate,
        scenario=req.scenario,
        months=req.months,
        description=req.description,
    )
    _record_activity(
        "simulation",
        "POST /api/simulate",
        (req.description or "scenario")[:220],
        {"months": req.months, "risk_count": result.get("risk_count")},
        ok=not bool(result.get("error")),
    )
    if sheets_exporter_g:
        try:
            sheets_exporter_g.export_simulation_result(result, req.description or "")
        except Exception as exc:
            logger.warning(f"Simulation Sheets export: {exc}")
    return api_json(result)


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Training & Schema
# ═══════════════════════════════════════════════════════════════════════════════

@app.post("/api/train", dependencies=[Depends(_require_admin_key)])
async def train(req: TrainRequest):
    """Add DDL, documentation, or SQL example to the RAG vector store."""
    import hashlib as _hashlib

    # Content-hash deduplication — reject identical payloads to prevent
    # vector-store bloat and embedding-collision attacks (EXT08).
    content_hash = _hashlib.sha256(
        f"{req.type}:{req.content}:{req.metadata}".encode()
    ).hexdigest()
    existing = agent.get_training_data()
    for item in existing.get("items", []):
        # Hash is stored inside the metadata string as "[content_hash:xxxx]"
        item_meta = str(item.get("metadata", "") or "")
        if f"[content_hash:{content_hash}]" in item_meta or item.get("content_hash") == content_hash:
            return api_json({
                "id": item.get("id"), "type": req.type,
                "status": "duplicate", "message": "Identical content already indexed"
            })

    # Scan the training content before indexing — prevents supply-chain poisoning
    # (DDL backdoors, misleading documentation, SQL with information_schema queries)
    scan_result = pipeline.scanner.scan(req.content)
    if not scan_result.is_safe:
        raise HTTPException(
            400,
            f"Training content rejected by security scanner: {'; '.join(scan_result.threats)}"
        )
    # Embed content_hash in metadata so future identical payloads are deduped
    metadata_tagged = f"{req.metadata} [content_hash:{content_hash}]".strip()

    if req.type == "ddl":
        pid = agent.train_ddl(req.content, metadata_tagged)
        schema_linker_g.invalidate_cache()          # refresh schema context
    elif req.type == "documentation":
        pid = agent.train_documentation(req.content, metadata_tagged)
    elif req.type == "sql":
        pid = agent.train_sql(metadata_tagged, req.content)
    else:
        raise HTTPException(400, f"Unknown type '{req.type}'. Use: ddl / documentation / sql")
    return api_json({"id": pid, "type": req.type, "status": "added"})


@app.get("/api/training-data", dependencies=[Depends(_require_admin_key)])
async def get_training_data():
    """List all stored training data from Qdrant."""
    return api_json(agent.get_training_data())


@app.delete("/api/training-data", dependencies=[Depends(_require_admin_key)])
async def remove_training(req: RemoveTrainingRequest):
    """Remove a specific training item by collection + point_id."""
    ok = agent.remove_training_data(req.collection, req.point_id)
    return api_json({"removed": ok})


@app.post("/api/correct", dependencies=[Depends(_require_admin_key)])
async def correct(req: CorrectionRequest):
    """Submit a human correction — agent learns the correct SQL for a question."""
    # Rate limit: max 3 corrections per question per 5 minutes
    if not _check_correction_rate(req.question):
        raise HTTPException(
            429,
            f"Too many corrections for this question. "
            f"Limit: {_CORRECTION_MAX} per {_CORRECTION_WINDOW}s."
        )
    # Scan correction SQL to block malicious SQL injected via the correction API
    sql_scan = pipeline.scanner.scan_sql(req.correct_sql)
    if not sql_scan.is_safe:
        raise HTTPException(
            400,
            f"Correction SQL rejected: {'; '.join(sql_scan.threats)}"
        )
    agent.learn_from_correction(req.question, req.correct_sql)
    return api_json({"status": "learned", "question": req.question})


@app.get("/api/schema", dependencies=[Depends(_require_admin_key)])
async def get_schema():
    """Return full database schema: summary, table list, and DDL."""
    return api_json(
        {
            "schema": agent.db.get_schema_summary(),
            "tables": agent.db.get_tables(),
            "ddl": agent.db.get_all_ddl(),
        }
    )


@app.post("/api/schema/refresh", dependencies=[Depends(_require_admin_key)])
async def refresh_schema():
    """Invalidate the schema linker cache (call after DDL changes)."""
    schema_linker_g.invalidate_cache()
    return api_json({"status": "schema cache invalidated"})


@app.get("/api/domain-profile", dependencies=[Depends(_require_admin_key)])
async def get_domain_profile():
    """Return the auto-discovered domain profile."""
    try:
        db_temp = DatabaseConnector()
        profile = DomainProfileGenerator(db_temp).generate()
        db_temp.close()
        return api_json(profile.to_dict())
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Semantic Cache
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/cache/stats", dependencies=[Depends(_require_admin_key)])
async def cache_stats():
    """Return semantic cache statistics."""
    return api_json(semantic_cache_g.stats())


@app.post("/api/cache/clear", dependencies=[Depends(_require_admin_key)])
async def cache_clear():
    """Clear all entries from the semantic cache."""
    semantic_cache_g.clear()
    return api_json({"status": "semantic cache cleared"})


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Snapshots
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/snapshots", dependencies=[Depends(_require_admin_key)])
async def list_snapshots():
    """
    List the 50 most recent agent snapshots.
    Snapshots are now organised in per-query subfolders:
      snapshots/{query_slug}/{snap_id}.json
    Each entry includes folder, slug, size, and timestamp.
    """
    sdir = os.getenv("SNAPSHOT_DIR", "./snapshots")
    if not os.path.isdir(sdir):
        return api_json({"snapshots": []})
    # rglob picks up both flat legacy files and new subfolder files
    files = sorted(Path(sdir).rglob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    items = []
    for f in files[:50]:
        # folder = immediate parent dir name (slug), or "." for legacy flat files
        folder = f.parent.name if f.parent != Path(sdir) else "(legacy)"
        items.append({
            "id":        f.stem,
            "folder":    folder,
            "path":      str(f),
            "size_kb":   round(f.stat().st_size / 1024, 1),
            "created":   datetime.fromtimestamp(f.stat().st_mtime).isoformat(),
        })
    return api_json({"snapshots": items})


@app.get("/api/snapshots/{snap_id}", dependencies=[Depends(_require_admin_key)])
async def get_snapshot(snap_id: str):
    """
    Retrieve a snapshot by ID. Searches both the flat snapshots/ dir
    and all per-query subfolders (snapshots/{slug}/{snap_id}.json).
    """
    import re
    if not re.match(r'^[A-Za-z0-9_\-]+$', snap_id):
        raise HTTPException(400, "Invalid snapshot ID")
    sdir = os.getenv("SNAPSHOT_DIR", "./snapshots")
    # Search recursively across all subfolders
    matches = list(Path(sdir).rglob(f"{snap_id}.json"))
    if not matches:
        raise HTTPException(404, f"Snapshot '{snap_id}' not found")
    path = matches[0]  # take the first match
    return api_json(json.loads(path.read_text()))


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Scheduler (Phase 3)
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/scheduler/status")
async def scheduler_status():
    """List all scheduled jobs and their next run times."""
    if not scheduler_mgr_g:
        return api_json({"running": False, "message": "Scheduler not initialized"})
    return api_json(scheduler_mgr_g.get_status())


@app.post("/api/scheduler/trigger/{job_id}", dependencies=[Depends(_require_admin_key)])
async def trigger_job(job_id: str):
    """Manually trigger a scheduled job (for testing).

    Available job IDs:
      - daily_ap_aging
      - daily_anomaly_scan
      - daily_agent_digest
      - weekly_revenue_summary
      - weekly_forecast_refresh
      - monthly_budget_variance
    """
    if not scheduler_mgr_g:
        raise HTTPException(503, "Scheduler not initialized")
    result = scheduler_mgr_g.trigger_job(job_id)
    if "error" in result:
        raise HTTPException(404, result["error"])
    return api_json(result)


@app.post("/api/scheduler/pause", dependencies=[Depends(_require_admin_key)])
async def scheduler_pause():
    """Pause all scheduled jobs."""
    if not scheduler_mgr_g:
        raise HTTPException(503, "Scheduler not initialized")
    scheduler_mgr_g.pause_all()
    return api_json({"status": "all jobs paused"})


@app.post("/api/scheduler/resume", dependencies=[Depends(_require_admin_key)])
async def scheduler_resume():
    """Resume all scheduled jobs."""
    if not scheduler_mgr_g:
        raise HTTPException(503, "Scheduler not initialized")
    scheduler_mgr_g.resume_all()
    return api_json({"status": "all jobs resumed"})


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Delivery Health (Phase 2)
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/delivery/health")
async def delivery_health():
    """Check Email and Sheets API connectivity."""
    result = {}
    if email_sender_g:
        result["email"] = email_sender_g.health_check()
    else:
        result["email"] = {"status": "not_configured"}

    if sheets_exporter_g:
        result["sheets"] = sheets_exporter_g.health_check()
    else:
        result["sheets"] = {"status": "not_configured"}

    return api_json(result)


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — Activity log
# ═══════════════════════════════════════════════════════════════════════════════


@app.get("/api/activity", dependencies=[Depends(_require_admin_key)])
async def api_activity(limit: int = 100):
    """
    Recent agent events (JSONL-backed) plus today's summary in scheduler timezone.

    Use for dashboards or debugging; daily email + `Daily_Digest` sheet mirror this.
    """
    try:
        from zoneinfo import ZoneInfo

        today = datetime.now(ZoneInfo(settings.SCHEDULER_TIMEZONE)).date()
    except Exception:
        today = datetime.utcnow().date()
    log = get_activity_log()
    tail = log.read_tail(min(limit, 500))
    digest = log.summarize_local_day(today, settings.SCHEDULER_TIMEZONE)
    return api_json(
        {
            "timezone": settings.SCHEDULER_TIMEZONE,
            "today_summary": digest,
            "recent_events": tail,
            "log_path": str(log.path),
        }
    )


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — ReAct Agent
# ═══════════════════════════════════════════════════════════════════════════════

@app.post("/api/agent/stream")
async def api_agent_stream(req: AgentAskRequest, request: Request):
    """
    v4 hybrid Plan-and-Execute / ReAct agent endpoint (SSE streaming).

    Runs the AgentOrchestrator in a background thread and streams
    each event as it happens.

    Request body:
        question  (str)           — The natural language question.
        max_steps (int, optional) — Override AGENT_MAX_STEPS; hard-capped at 12.

    SSE event stream (v4 additions marked with *):
        {"type": "classification", "complexity": "simple|compound|multi_hop", ...}  *
        {"type": "planning",      "message": "..."}                                  *
        {"type": "plan",          "steps": [...], "reasoning": "..."}                *
        {"type": "thought",      "step": N, "content": "..."}
        {"type": "action",       "step": N, "action": "...", "action_input": {...}}
        {"type": "observation",  "step": N, "action": "...", "summary": "..."}
        {"type": "parallel_start", "wave": N, "steps": [...]}                       *
        {"type": "parallel_done",  "wave": N, "completed": [...]}                   *
        {"type": "critic_warning", "step": N, "issues": [...]}                      *
        {"type": "hitl_gate",    "step": N, "amount": float, "issues": [...]}       *
        {"type": "error",        "step": N, "source": "...", "error": "..."}
        {"type": "synthesizing"}
        {"type": "report",       "report": {...}}
        {"type": "cache_hit",    "snap_id": "...", "report": {...}}
        {"type": "done",         "partial": bool, "exit_reason": "complete|max_steps|total_timeout"}
    """
    import queue as _queue
    import threading

    if agent_orchestrator_g is None:
        raise HTTPException(503, "AgentOrchestrator not initialised — check server startup logs.")

    question = req.question.strip()
    if not question:
        raise HTTPException(400, "Question must not be empty.")

    # ── 0. Delivery requires admin key ────────────────────────────────
    # Email/Sheets delivery is a privileged action — gate it behind the
    # same API key used for other admin endpoints so unauthenticated
    # callers cannot trigger outbound sends.
    if req.deliver:
        expected = os.getenv("AGENT_API_KEY", "")
        api_key  = request.headers.get("X-API-Key", "")
        if not expected or api_key != expected:
            raise HTTPException(401, "deliver=true requires a valid X-API-Key header")

    # ── 1. Server-side step cap ───────────────────────────────────────
    max_steps = min(
        req.max_steps if req.max_steps is not None else settings.AGENT_MAX_STEPS,
        12,
    )

    # ── 2. Security scan (pre-flight) ─────────────────────────────────
    try:
        scan = agent_orchestrator_g.scanner.scan(question)
        if not scan.is_safe:
            reason = "; ".join(scan.threats) if scan.threats else "Security scan blocked this request."
            async def _blocked():
                yield f"data: {json.dumps({'type': 'error', 'source': 'security_scan', 'error': reason})}\n\n"
                yield f"data: {json.dumps({'type': 'done', 'partial': True, 'exit_reason': 'security_blocked'})}\n\n"
            return StreamingResponse(_blocked(), media_type="text/event-stream")
    except Exception as exc:
        logger.warning(f"Security scan failed (allowing through): {exc}")

    # ── 2b. Delivery helper ───────────────────────────────────────────
    async def _deliver_agent_result(report: dict, snap_id: str):
        if not req.deliver:
            return
        if email_sender_g:
            try:
                await asyncio.to_thread(
                    email_sender_g.send_agent_report,
                    to=settings.ALERT_RECIPIENTS,
                    report=report,
                    question=question,
                    snap_id=snap_id
                )
            except Exception as e:
                logger.error(f"Agent email delivery failed: {e}")
        if sheets_exporter_g:
            try:
                await asyncio.to_thread(
                    sheets_exporter_g.export_agent_result,
                    report=report,
                    question=question,
                    snap_id=snap_id
                )
            except Exception as e:
                logger.error(f"Agent sheets export failed: {e}")

    # ── 3. Agent cache lookup (dedicated agent_cache collection) ───────
    # We use a hash of the normalised question as the cache key to avoid
    # false positives on semantically similar but structurally different
    # multi-hop queries.
    import hashlib
    q_hash = hashlib.sha256(question.lower().strip().encode()).hexdigest()
    try:
        from core.qdrant_store import QdrantStore as _QdrantStore
        from core.embeddings import OllamaEmbeddings as _Embed
        _embed = _Embed()
        _agent_cache_store = _QdrantStore(embeddings=_embed, collection_prefix="agent_")
        cached_result = _agent_cache_store.search(
            collection="agent_query_cache",
            query=question,
            limit=1,
            score_threshold=settings.CACHE_SIMILARITY_THRESHOLD,
        )
        if cached_result:
            hit = cached_result[0]
            snap_id = hit.get("snap_id")
            # Try to load full payload from disk (check sub-folders too)
            snap_path = os.path.join(settings.SNAPSHOT_DIR, f"{snap_id}.json")
            if snap_id and not os.path.exists(snap_path):
                # v4: snapshots are in query-slug sub-folders
                for sub in os.listdir(settings.SNAPSHOT_DIR):
                    candidate = os.path.join(settings.SNAPSHOT_DIR, sub, f"{snap_id}.json")
                    if os.path.exists(candidate):
                        snap_path = candidate
                        break
            if snap_id and os.path.exists(snap_path):
                with open(snap_path, encoding="utf-8") as f:
                    cached_report = json.load(f)
                async def _cache_stream():
                    yield f"data: {json.dumps({'type': 'cache_hit', 'snap_id': snap_id})}\n\n"
                    yield f"data: {json.dumps({'type': 'report', 'report': cached_report.get('report', {})})}\n\n"
                    await _deliver_agent_result(cached_report.get('report', {}), snap_id)
                    yield f"data: {json.dumps({'type': 'done', 'partial': False, 'exit_reason': 'cache_hit'})}\n\n"
                _record_activity("agent_cache_hit", "api_agent_stream", question[:120])
                return StreamingResponse(_cache_stream(), media_type="text/event-stream")
    except Exception as exc:
        logger.debug(f"Agent cache lookup skipped: {exc}")

    # ── 4. Run the ReAct loop in a background thread ──────────────────
    event_q: _queue.Queue = _queue.Queue()

    def _run_in_thread():
        agent_orchestrator_g.run(
            question=question,
            max_steps=max_steps,
            event_queue=event_q,
        )

    thread = threading.Thread(target=_run_in_thread, daemon=True)
    thread.start()

    # ── 5. SSE generator: drain the queue until sentinel ──────────────
    # Capture client info up-front so the end-of-stream access log line
    # matches uvicorn's standard format.
    _client = request.client
    _client_str = f"{_client.host}:{_client.port}" if _client else "-"
    _http_version = request.scope.get("http_version", "1.1")
    _stream_started = _time.perf_counter()

    async def _sse_generator():
        loop = asyncio.get_event_loop()
        exit_status = 200
        try:
            while True:
                try:
                    # Poll queue in executor so we don't block the event loop
                    event = await loop.run_in_executor(None, lambda: event_q.get(timeout=5))
                except _queue.Empty:
                    # Send SSE keep-alive comment to prevent client disconnect
                    yield ": keep-alive\n\n"
                    continue

                yield f"data: {json.dumps(event, default=str)}\n\n"

                if event.get("type") == "report":
                    rep = event.get("report", {})
                    snap = rep.get("snapshot_id", "")
                    await _deliver_agent_result(rep, snap)

                if event.get("type") == "done":
                    break
        except Exception:
            exit_status = 500
            raise
        finally:
            # Log activity after stream closes
            _record_activity("agent_run", "api_agent_stream", question[:120])
            # Emit access-log line *after* task completion. Uvicorn's
            # default early line for this route is suppressed by
            # _SuppressAgentStreamAccess so this is the only one shown.
            _elapsed = _time.perf_counter() - _stream_started
            _status_phrase = "OK" if exit_status == 200 else "Internal Server Error"
            _agent_stream_access_log.info(
                '%s - "POST /api/agent/stream HTTP/%s" %d %s (%.2fs)',
                _client_str, _http_version, exit_status, _status_phrase, _elapsed,
            )

    return StreamingResponse(_sse_generator(), media_type="text/event-stream")


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("SERVER_PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
