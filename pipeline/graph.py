"""
LangGraph Pipeline — 13-Node Grandmaster BI Pipeline
======================================================
Nodes (in order):
  1.  security_scan_node            — OWASP threat detection
  2.  semantic_cache_check_node     — cosine-similarity cache lookup
  3.  schema_linking_node           — MDL table/column pruning (CHESS)
  4.  sql_generation_node           — qwen3:8b + CoT + schema links
  5.  sql_validation_node           — sqlglot AST + LIMIT cap
  6.  sql_execution_with_retry_node — DuckDB exec + self-correction loop
  7.  property_test_node            — financial invariant checks
  8.  metamorphic_test_node         — cross-query consistency
  9.  result_interpretation_node    — NL summary + key insights
 10.  report_generation_node        — BI executive report
 11.  chart_generation_node         — Plotly code via LLM
 12.  cache_store_node              — persist to semantic cache
 13.  snapshot_node                 — time-travel debug snapshot
"""
import json, os, logging, re, uuid
from datetime import datetime
from typing import Optional, TypedDict

logger = logging.getLogger(__name__)

MAX_SQL_RETRIES = int(os.getenv("SQL_MAX_RETRIES", "3"))

# ── Chart-code safety sanitizer ─────────────────────────────────────────────
_CHART_DANGEROUS_PATTERNS = re.compile(
    r"\b(os\s*\.|subprocess|__import__|exec\s*\(|eval\s*\(|open\s*\(|"
    r"importlib|shutil|pathlib\.Path|socket\.|urllib\.request|"
    r"requests\.get|httpx\.|pickle|marshal|compile\s*\()",
    re.IGNORECASE,
)
_CHART_ALLOWED_IMPORTS = re.compile(
    r"^import\s+(plotly|pandas|numpy|math|datetime|collections|itertools)",
    re.IGNORECASE,
)
_CHART_FROM_IMPORT = re.compile(
    r"^from\s+(plotly|pandas|numpy|math|datetime|collections|itertools)\b",
    re.IGNORECASE,
)


def _sanitize_chart_code(code: str) -> str:
    """
    Strip dangerous patterns from LLM-generated chart code.

    Removes any line that imports an unsafe module and any line containing
    a dangerous call pattern (os.system, subprocess, exec, eval, etc.).
    Returns empty string if nothing safe remains.
    """
    if not code:
        return code
    safe_lines = []
    for line in code.splitlines():
        stripped = line.strip()
        # Allow only plotly/pandas/numpy/math/datetime imports
        if stripped.startswith("import ") or stripped.startswith("from "):
            if not (_CHART_ALLOWED_IMPORTS.match(stripped) or
                    _CHART_FROM_IMPORT.match(stripped)):
                logger.warning("chart_sanitizer: blocked import line: %s", stripped[:80])
                continue
        # Strip lines with dangerous call patterns
        if _CHART_DANGEROUS_PATTERNS.search(stripped):
            logger.warning("chart_sanitizer: blocked dangerous call: %s", stripped[:80])
            continue
        safe_lines.append(line)
    return "\n".join(safe_lines)


# ═══════════════════════════════════════════════════════════════════════
# STATE
# ═══════════════════════════════════════════════════════════════════════

class AgentStateBase(TypedDict):
    """Full typed pipeline state."""
    # Core
    question:          str
    is_safe:           bool
    error:             Optional[str]
    pipeline_log:      list

    # Nodes 1-2
    security_scan:     Optional[dict]
    cache_hit:         bool

    # Node 3
    schema_links:      Optional[dict]

    # Nodes 4-6
    generated_sql:     Optional[str]
    validation_result: Optional[dict]
    query_result:      Optional[dict]
    sql_corrections:   int             # number of self-correction retries used

    # Nodes 7-8
    property_check:    Optional[dict]
    metamorphic_check: Optional[dict]

    # Nodes 9-10
    interpretation:    Optional[dict]
    report:            Optional[dict]

    # Nodes 11-13
    chart_code:        Optional[str]
    snapshot_id:       Optional[str]

    # Forecasting (Phase 1 extension)
    is_forecast:       bool
    forecast_result:   Optional[dict]


class AgentState(AgentStateBase, total=False):
    skip_snapshot:     bool            # skip snapshotting if true


def make_initial_state(question: str) -> AgentState:
    return AgentState(
        question=question,
        is_safe=True,
        error=None,
        pipeline_log=[],
        security_scan=None,
        cache_hit=False,
        schema_links=None,
        generated_sql=None,
        validation_result=None,
        query_result=None,
        sql_corrections=0,
        property_check=None,
        metamorphic_check=None,
        interpretation=None,
        report=None,
        chart_code=None,
        snapshot_id=None,
        is_forecast=False,
        forecast_result=None,
    )


# ═══════════════════════════════════════════════════════════════════════
# HELPER
# ═══════════════════════════════════════════════════════════════════════

def _log(state: AgentState, node: str, passed: bool, **extra) -> AgentState:
    state["pipeline_log"].append({
        "node": node, "passed": passed,
        "ts": datetime.utcnow().isoformat(),
        **extra,
    })
    return state


# ═══════════════════════════════════════════════════════════════════════
# NODES
# ═══════════════════════════════════════════════════════════════════════

# ── Node 1 ──────────────────────────────────────────────────────────────
def security_scan_node(state: AgentState, scanner) -> AgentState:
    """OWASP-aligned security scan on the raw user question."""
    from safety.security_scanner import SecurityScanner
    sc = scanner or SecurityScanner()
    result = sc.scan(state["question"])
    state["security_scan"] = result.to_dict()
    state["is_safe"]        = result.is_safe
    state = _log(state, "security_scan", result.is_safe,
                 severity=result.severity, threats=result.threats)
    if not result.is_safe:
        state["error"] = (
            f"Security threat detected [{result.severity}]: "
            f"{', '.join(result.threats)}"
        )
    return state


# ── Node 2 ──────────────────────────────────────────────────────────────
def semantic_cache_check_node(state: AgentState, cache) -> AgentState:
    """Check semantic cache — return cached state on hit, skip rest of pipeline."""
    if cache is None:
        return state
    try:
        cached = cache.get(state["question"])
        if cached:
            # Merge cached state fields into current state
            for k, v in cached.items():
                state[k] = v
            state["cache_hit"] = True
            state = _log(state, "semantic_cache", True,
                         score=cached.get("cache_score"),
                         cached_q=cached.get("cached_question", "")[:60])
    except Exception as exc:
        logger.warning(f"Cache check error: {exc}")
        state = _log(state, "semantic_cache", False, error=str(exc))
    return state


# ── Node 3 ──────────────────────────────────────────────────────────────
def schema_linking_node(state: AgentState, linker) -> AgentState:
    """MDL-inspired schema linking — prune irrelevant tables before SQL gen."""
    if linker is None:
        return state
    try:
        links = linker.link(state["question"])
        state["schema_links"] = links.to_dict()
        state = _log(state, "schema_linking", True,
                     tables=links.relevant_tables,
                     confidence=links.confidence)
    except Exception as exc:
        logger.warning(f"Schema linking error: {exc}")
        state = _log(state, "schema_linking", False, error=str(exc))
    return state


# ── Node 4 ──────────────────────────────────────────────────────────────
def sql_generation_node(state: AgentState, agent) -> AgentState:
    """Generate SQL via RAG + LLM with CoT prompting and schema links."""
    try:
        sql = agent.generate_sql(
            state["question"],
            schema_links=state.get("schema_links"),
        )
        state["generated_sql"] = sql
        state = _log(state, "sql_generation", True, sql=sql)
    except ConnectionError as exc:
        state["error"] = str(exc)
        state["interpretation"] = {
            "summary": str(exc),
            "short_answer": "LLM service is not available on this instance.",
            "insights": ["Ensure Ollama is running with a model loaded, or set OLLAMA_HOST to a remote instance."],
            "data_quality": {},
        }
        state = _log(state, "sql_generation", False, error=str(exc))
    except Exception as exc:
        state["error"] = f"SQL generation failed: {exc}"
        state = _log(state, "sql_generation", False, error=str(exc))
    return state


# ── Node 5 ──────────────────────────────────────────────────────────────
def sql_validation_node(state: AgentState, validator) -> AgentState:
    """Validate SQL syntax, blocked commands, table whitelist, and LIMIT cap."""
    from safety.sql_validator import SQLValidator
    val = validator or SQLValidator()
    result = val.validate(state["generated_sql"])
    state["validation_result"] = result.to_dict()
    state = _log(state, "sql_validation", result.is_valid,
                 errors=result.errors, warnings=result.warnings)
    if not result.is_valid:
        state["error"] = f"SQL validation failed: {', '.join(result.errors)}"
        state["is_safe"] = False
    else:
        state["generated_sql"] = result.sanitized_sql
    return state


# ── Node 6 ──────────────────────────────────────────────────────────────
def sql_execution_with_retry_node(state: AgentState, agent, validator) -> AgentState:
    """
    Execute SQL against DuckDB.  On failure, invoke self-correction loop:
      1. Feed (question, bad_sql, error, schema) to LLM for a fix.
      2. Re-validate the corrected SQL.
      3. Retry execution.
    Repeats up to MAX_SQL_RETRIES times before giving up.
    """
    from safety.sql_validator import SQLValidator
    sql            = state["generated_sql"]
    question       = state["question"]
    retries        = 0
    previous_error = None   # Fix 3: circuit breaker — stop if same error repeats

    # Build schema context for self-correction (use pruned DDL if available)
    schema_links  = state.get("schema_links") or {}
    schema_ctx    = schema_links.get("pruned_ddl") or ""
    if not schema_ctx:
        try:
            schema_ctx = agent.db.get_schema_summary()
        except Exception:
            schema_ctx = "(schema unavailable)"

    while True:
        try:
            df = agent.run_sql(sql)
            preview = df.head(20).to_dict(orient="records")
            state["query_result"] = {
                "rows":    len(df),
                "columns": list(df.columns),
                "preview": preview,
                "data":    preview,  # alias for email/sheets/jobs
                "dtypes":  {c: str(df[c].dtype) for c in df.columns},
            }
            state["_dataframe"]    = df
            state["sql_corrections"] = retries
            state = _log(state, "sql_execution", True,
                         rows=len(df), corrections=retries)
            return state

        except Exception as exc:
            error_msg = str(exc)

            # Fix 3: Circuit breaker — identical error on consecutive attempts
            # means the LLM is generating the same broken SQL every time.
            # Stop immediately instead of burning MAX_SQL_RETRIES LLM calls.
            if error_msg == previous_error:
                state["error"] = (
                    f"SQL self-correction stuck in loop after {retries} attempt(s) "
                    f"(repeated error): {error_msg}"
                )
                state["sql_corrections"] = retries
                state = _log(state, "sql_execution", False,
                             error=state["error"], corrections=retries)
                return state

            previous_error = error_msg
            retries += 1

            if retries > MAX_SQL_RETRIES:
                state["error"] = (
                    f"SQL execution failed after {MAX_SQL_RETRIES} correction "
                    f"attempts: {error_msg}"
                )
                state["sql_corrections"] = retries - 1
                state = _log(state, "sql_execution", False,
                             error=error_msg, corrections=retries - 1)
                return state

            logger.info(
                f"SQL execution error (attempt {retries}/{MAX_SQL_RETRIES}), "
                f"invoking self-correction: {error_msg[:120]}"
            )
            state = _log(state, f"sql_self_correction_{retries}", False,
                         error=error_msg, bad_sql=sql)

            # Self-correction: ask LLM to fix the SQL
            try:
                corrected = agent.llm.self_correct_sql(
                    question=question,
                    bad_sql=sql,
                    error_message=error_msg,
                    schema_context=schema_ctx,
                    attempt=retries,
                )
                # Re-validate the corrected SQL
                val = validator or SQLValidator()
                val_result = val.validate(corrected)
                if val_result.is_valid:
                    sql = val_result.sanitized_sql
                    state["generated_sql"] = sql
                    state["validation_result"] = val_result.to_dict()
                else:
                    logger.warning(
                        f"Corrected SQL failed validation: {val_result.errors}"
                    )
                    # Propagate validation errors to next correction attempt
                    # so the LLM knows about truncation/unclosed parens.
                    error_msg = f"{error_msg} | Validation: {'; '.join(val_result.errors)}"
                    # Use the corrected SQL as base for next attempt
                    # (it may be closer to valid than the original)
                    if corrected.strip().upper().startswith(("SELECT", "WITH")):
                        sql = corrected
            except Exception as fix_exc:
                logger.warning(f"Self-correction LLM call failed: {fix_exc}")


# ── Node 7 ──────────────────────────────────────────────────────────────
def property_test_node(state: AgentState, tester) -> AgentState:
    """Financial invariant checks (non-blocking)."""
    from safety.property_tester import PropertyTester
    pt = tester or PropertyTester()
    df = state.get("_dataframe")
    result = pt.test(df, state.get("generated_sql", ""), state["question"])
    state["property_check"] = result.to_dict()
    state = _log(state, "property_test", result.passed,
                 violations=result.violations, warnings=result.warnings)
    return state


# ── Node 8 ──────────────────────────────────────────────────────────────
def metamorphic_test_node(state: AgentState, tester) -> AgentState:
    """Cross-query consistency checks (non-blocking)."""
    from safety.metamorphic_tester import MetamorphicTester
    mt = tester or MetamorphicTester()
    df = state.get("_dataframe")
    result = mt.test(state["question"], state.get("generated_sql", ""), df)
    state["metamorphic_check"] = result.to_dict()
    state = _log(state, "metamorphic_test", result.consistent,
                 discrepancies=result.discrepancies)
    return state


# ── Node 9 ──────────────────────────────────────────────────────────────
def result_interpretation_node(state: AgentState, interpreter) -> AgentState:
    """Convert raw query results into a natural-language answer + insights."""
    if interpreter is None:
        return state
    df = state.get("_dataframe")
    if df is None:
        state = _log(state, "result_interpretation", False, error="No dataframe")
        return state
    try:
        interp = interpreter.interpret(
            question=state["question"],
            sql=state.get("generated_sql", ""),
            df=df,
        )
        state["interpretation"] = interp.to_dict()
        state = _log(state, "result_interpretation", True,
                     summary_len=len(interp.summary),
                     insight_count=len(interp.insights))
    except Exception as exc:
        logger.warning(f"Result interpretation failed: {exc}")
        state = _log(state, "result_interpretation", False, error=str(exc))
    return state


# ── Node 10 ─────────────────────────────────────────────────────────────
def report_generation_node(state: AgentState, interpreter) -> AgentState:
    """Generate full BI report: executive summary, findings, recommendations."""
    if interpreter is None:
        return state
    df = state.get("_dataframe")
    if df is None:
        state = _log(state, "report_generation", False, error="No dataframe")
        return state
    try:
        from core.result_interpreter import Interpretation
        raw_interp = state.get("interpretation") or {}
        interp_obj = Interpretation(
            summary=raw_interp.get("summary", ""),
            short_answer=raw_interp.get("short_answer", ""),
            insights=raw_interp.get("insights", []),
            data_quality=raw_interp.get("data_quality", {}),
        )
        report = interpreter.generate_report(
            question=state["question"],
            sql=state.get("generated_sql", ""),
            df=df,
            interpretation=interp_obj,
        )
        state["report"] = report.to_dict()
        state = _log(state, "report_generation", True,
                     findings=len(report.key_findings))
    except Exception as exc:
        logger.warning(f"Report generation failed: {exc}")
        state = _log(state, "report_generation", False, error=str(exc))
    return state


# ── Node 11 ─────────────────────────────────────────────────────────────
def chart_generation_node(state: AgentState, agent) -> AgentState:
    """Generate Plotly chart Python code (non-blocking)."""
    df = state.get("_dataframe")
    if df is None or len(df) == 0 or len(df.columns) < 2:
        return state
    try:
        chart_code = agent.llm.generate_chart_code(
            question=state["question"],
            sql=state.get("generated_sql", ""),
            columns=list(df.columns),
            sample_data=df.head(5).to_string(),
        )
        state["chart_code"] = _sanitize_chart_code(chart_code)
        state = _log(state, "chart_generation", True)
    except Exception as exc:
        state = _log(state, "chart_generation", False, error=str(exc))
    return state


# ── Node 12 ─────────────────────────────────────────────────────────────
def cache_store_node(state: AgentState, cache) -> AgentState:
    """Persist successful pipeline state to semantic cache."""
    if cache is None or state.get("error") or state.get("cache_hit"):
        return state
    try:
        cache.put(state["question"], state)
        state = _log(state, "cache_store", True)
    except Exception as exc:
        state = _log(state, "cache_store", False, error=str(exc))
    return state


# ── Node 13 ─────────────────────────────────────────────────────────────
def snapshot_node(state: AgentState, snapshot_dir: str = None) -> AgentState:
    """Save full pipeline state to disk for time-travel debugging."""
    if state.get("skip_snapshot"):
        return state
    sdir = snapshot_dir or os.getenv("SNAPSHOT_DIR", "./snapshots")
    os.makedirs(sdir, exist_ok=True)
    snap_id  = (
        f"snap_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}"
        f"_{uuid.uuid4().hex[:6]}"
    )
    snap = {k: v for k, v in state.items() if k != "_dataframe"}
    snap_path = os.path.join(sdir, f"{snap_id}.json")
    try:
        with open(snap_path, "w") as f:
            json.dump(snap, f, indent=2, default=str)
        state["snapshot_id"] = snap_id
        state = _log(state, "snapshot", True, snapshot_id=snap_id)
    except Exception as exc:
        state = _log(state, "snapshot", False, error=str(exc))
    return state


# ═══════════════════════════════════════════════════════════════════════
# PIPELINE ORCHESTRATOR
# ═══════════════════════════════════════════════════════════════════════

class FinancialPipeline:
    """
    13-node grandmaster BI pipeline.

    Orchestrates all nodes in sequence, handling early exits on security
    failures or execution errors, and always saving a snapshot for debugging.
    """

    def __init__(
        self,
        agent,
        scanner=None,
        validator=None,
        prop_tester=None,
        meta_tester=None,
        snapshot_dir=None,
        schema_linker=None,
        semantic_cache=None,
        result_interpreter=None,
    ):
        self.agent             = agent
        self.scanner           = scanner
        self.validator         = validator
        self.prop_tester       = prop_tester
        self.meta_tester       = meta_tester
        self.snapshot_dir      = snapshot_dir
        self.schema_linker     = schema_linker
        self.semantic_cache    = semantic_cache
        self.result_interpreter = result_interpreter

    def run(self, question: str, skip_snapshot: bool = False) -> AgentState:
        """Execute the full 13-node pipeline and return enriched state.

        Args:
            question:       Natural-language question.
            skip_snapshot:  If True, suppress the pipeline-level snapshot
                            (used when the agent orchestrator saves its own).
        """
        state = make_initial_state(question)
        if skip_snapshot:
            state["skip_snapshot"] = True
        logger.info(f"Pipeline START: '{question[:60]}'")

        # ── Node 1: Security scan ────────────────────────────────────────
        state = security_scan_node(state, self.scanner)
        if not state["is_safe"]:
            logger.warning(f"Pipeline BLOCKED (security): {state['error']}")
            return snapshot_node(state, self.snapshot_dir)

        # ── Node 2: Semantic cache check ────────────────────────────────
        state = semantic_cache_check_node(state, self.semantic_cache)
        if state.get("cache_hit"):
            logger.info("Pipeline SHORT-CIRCUIT (cache hit)")
            # Still run chart gen & snapshot on cache hits for freshness
            state = chart_generation_node(state, self.agent)
            return snapshot_node(state, self.snapshot_dir)

        # ── Node 3: Schema linking ───────────────────────────────────────
        state = schema_linking_node(state, self.schema_linker)

        # ── Node 4: SQL generation ───────────────────────────────────────
        state = sql_generation_node(state, self.agent)
        if state.get("error"):
            return snapshot_node(state, self.snapshot_dir)

        # ── Node 5: SQL validation ───────────────────────────────────────
        state = sql_validation_node(state, self.validator)
        if not state.get("validation_result", {}).get("is_valid", False):
            return snapshot_node(state, self.snapshot_dir)

        # ── Node 6: SQL execution with self-correction ───────────────────
        state = sql_execution_with_retry_node(state, self.agent, self.validator)
        if state.get("error"):
            return snapshot_node(state, self.snapshot_dir)

        # ── Node 7: Property testing (non-blocking) ──────────────────────
        state = property_test_node(state, self.prop_tester)

        # ── Node 8: Metamorphic testing (non-blocking) ───────────────────
        state = metamorphic_test_node(state, self.meta_tester)

        # ── Node 9: Result interpretation ────────────────────────────────
        state = result_interpretation_node(state, self.result_interpreter)

        # ── Node 10: BI report generation ────────────────────────────────
        state = report_generation_node(state, self.result_interpreter)

        # ── Node 11: Chart generation (non-blocking) ─────────────────────
        state = chart_generation_node(state, self.agent)

        # ── Node 12: Cache store ─────────────────────────────────────────
        state = cache_store_node(state, self.semantic_cache)

        # ── Node 13: Snapshot ────────────────────────────────────────────
        state = snapshot_node(state, self.snapshot_dir)

        rows = state.get("query_result", {}).get("rows", 0)
        logger.info(f"Pipeline COMPLETE: {rows} rows | "
                    f"corrections={state.get('sql_corrections', 0)} | "
                    f"cache_hit={state.get('cache_hit', False)}")
        return state
