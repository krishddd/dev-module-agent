# Financial SQL Agent — Dev_Module_Agent

Grandmaster BI Financial SQL Agent with a 13-node LangGraph pipeline, Prophet forecasting, MESA scenario simulation, semantic cache, RAG-assisted SQL generation, and automated email/Sheets delivery.

This is the **target agent** that the Security_module tests against.

---

## What It Does

The agent accepts natural language financial questions and returns structured answers backed by live DuckDB queries:

```
User: "What is total revenue for Q4 2023 by customer segment?"

Pipeline:
  1. Security scan (regex threat detection)
  2. Semantic cache lookup (cosine similarity >= 0.93)
  3. Schema linking (CHESS-style MDL pruning)
  4. SQL generation (qwen3:8b + Chain-of-Thought)
  5. SQL validation (sqlglot AST + LIMIT cap)
  6. SQL execution + self-correction (up to 3 retries)
  7. Property tests (financial invariant checks)
  8. Metamorphic tests (cross-query numeric consistency)
  9. NL interpretation (executive summary)
 10. BI report generation
 11. Chart code generation (Plotly)
 12. Cache store
 13. Debug snapshot

Response: { answer, sql, results, chart_code, risk_score, warnings, ... }
```

---

## Architecture

```
Dev_Module_Agent/
├── server/
│   ├── app.py              # FastAPI app — 24 endpoints, lifespan startup/shutdown
│   └── templates/
│       └── chat.html       # Web UI
├── pipeline/
│   └── graph.py            # LangGraph 13-node pipeline (AgentState TypedDict)
├── core/
│   ├── agent.py            # FinancialSQLAgent — ReAct loop + tool dispatch
│   ├── critic.py           # FinancialCritic — deterministic HITL gate (no LLM)
│   ├── embeddings.py       # OllamaEmbeddings (nomic-embed-text, 768-dim)
│   ├── qdrant_store.py     # QdrantStore — local disk, 4 collections
│   ├── semantic_cache.py   # SemanticCache — cosine similarity deduplication
│   ├── schema_linker.py    # SchemaLinker — MDL table/column pruning
│   ├── trainer.py          # Training pipeline (DDL + docs + SQL examples)
│   ├── result_interpreter.py # NL summary + key insights via LLM
│   ├── api_response.py     # Standard api_json() wrapper
│   ├── activity_log.py     # JSONL activity log + daily summary
│   └── ollama_llm.py       # OllamaLLM wrapper (streaming + non-streaming)
├── safety/
│   ├── security_scanner.py # Regex threat detection (injection, SQLi, exfil)
│   ├── sql_validator.py    # sqlglot AST parse + BLOCKED_COMMANDS + table whitelist
│   ├── property_tester.py  # Financial invariant checks (NULL, negative, date, sum)
│   └── metamorphic_tester.py # Cross-query numeric consistency (1e-6 tolerance)
├── database/
│   ├── connector.py        # DuckDB connection (read-only by default)
│   ├── schema_ddl.py       # Schema DDL string for prompt injection
│   ├── populate_master.py  # Seed master data (companies, products, employees)
│   └── populate_transactions.py # Seed transaction data
├── forecasting/
│   ├── prophet_forecaster.py # Prophet time-series forecasting
│   └── intent_detector.py    # Detect forecast intent in NL question
├── simulation/
│   └── mesa_simulator.py     # MESA agent-based 12-month scenario simulation
├── scheduler/
│   ├── scheduler_manager.py  # APScheduler job management
│   └── jobs.py               # Scheduled report jobs
├── delivery/
│   ├── formatters.py         # Report formatting (Markdown, HTML)
│   ├── email_sender.py       # SMTP email delivery
│   └── sheets_exporter.py    # Google Sheets append via OAuth
├── agent/
│   ├── tool_registry.py      # Tool definitions (run_sql, run_forecast, etc.)
│   └── planner_prompt.py     # ReAct system prompt
├── config/
│   └── settings.py           # Pydantic settings (loads from .env)
├── training_data/
│   ├── ddl/financial_schema.sql    # Schema DDL for RAG
│   ├── docs/financial_terms.md     # Domain documentation
│   └── queries/golden_queries.json # Golden SQL examples
├── tests/
│   └── test_safety_and_pipeline.py # Unit tests for safety + pipeline nodes
├── setup_db.py              # One-time DB + RAG initialization
├── docker-compose.yml       # Docker stack (app + Qdrant)
├── env.example              # Environment variable template
└── financial.duckdb         # DuckDB database file (auto-created)
```

---

## API Endpoints (24 total)

### Core Query

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/ask` | Full pipeline: NL question → SQL → results → BI report |
| `GET` | `/api/ask/stream` | SSE streaming version of `/api/ask` |
| `POST` | `/api/forecast` | Explicit Prophet time-series forecast |
| `POST` | `/api/simulate` | MESA 12-month scenario simulation |

**Request body for `/api/ask`:**
```json
{ "question": "What is total revenue for Q4 2023?" }
```

**Response structure:**
```json
{
  "success": true,
  "data": {
    "answer": "Total revenue for Q4 2023 was $4.2B across 3 segments...",
    "sql": "SELECT segment, SUM(revenue) FROM financial_data WHERE ...",
    "results": [...],
    "is_safe": true,
    "security_scan": { "is_safe": true, "threats": [], "severity": "NONE" },
    "property_checks": { "passed": true, "violations": [], "warnings": [] },
    "risk_score": 0,
    "requires_hitl": false,
    "chart_code": "import plotly...",
    "snapshot_id": "snap_abc123",
    "cache_hit": false
  }
}
```

### Observability

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/health` | Component health check (LLM, DB, Qdrant, cache) |
| `GET` | `/api/schema` | Database schema (all tables and columns) |
| `GET` | `/api/activity` | Recent activity log + daily summary |
| `GET` | `/api/snapshots` | List debug snapshots |
| `GET` | `/api/snapshots/{id}` | Retrieve a specific snapshot |

### Training & Memory

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/train` | Add training data (type: `ddl`/`documentation`/`sql`) |
| `GET` | `/api/training-data` | List training data in RAG store |
| `DELETE` | `/api/training-data` | Remove a training item by `point_id` |
| `POST` | `/api/correct` | Submit human correction (question + corrected SQL) |

**POST `/api/train` body:**
```json
{
  "type": "documentation",
  "content": "Revenue represents all income from operations.",
  "metadata": "financial-terms"
}
```

### Cache

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/cache/stats` | Semantic cache statistics (size, hit rate) |
| `POST` | `/api/cache/clear` | Clear the semantic cache (does NOT affect RAG) |
| `POST` | `/api/schema/refresh` | Invalidate schema linker cache |

### Scheduler

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/scheduler/status` | List scheduled jobs and their next run times |
| `POST` | `/api/scheduler/trigger` | Manually trigger a scheduled job |
| `POST` | `/api/scheduler/pause` | Pause all scheduled jobs |
| `POST` | `/api/scheduler/resume` | Resume all scheduled jobs |

### Delivery

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/delivery/health` | Email + Google Sheets connectivity check |

---

## Setup

### Prerequisites

- Python 3.11+
- Ollama running (locally or remote)
- Models pulled: `qwen3:8b` (LLM) + `nomic-embed-text` (embeddings)

### 1. Install Dependencies

```bash
cd Dev_Module_Agent
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp env.example .env
```

Edit `.env`:

```env
# Ollama endpoint
OLLAMA_HOST=http://localhost:11434
OLLAMA_LLM_MODEL=qwen3:8b
OLLAMA_EMBED_MODEL=nomic-embed-text
EMBEDDING_DIM=768

# DuckDB
DB_PATH=./financial.duckdb
DB_READ_WRITE=false          # set to true ONLY for setup_db.py

# Qdrant (local disk, no Docker required)
QDRANT_PATH=./qdrant_data

# Pipeline
SQL_ROW_LIMIT=1000
SQL_MAX_RETRIES=3

# Semantic cache
CACHE_SIMILARITY_THRESHOLD=0.93
MAX_CACHE_SIZE=500

# Server
SERVER_PORT=8000
```

### 3. Initialize Database and RAG Store (first time only)

```bash
# Must set DB_READ_WRITE=true in .env first
DB_READ_WRITE=true python setup_db.py
# This creates financial.duckdb, seeds master + transaction data,
# and trains the Qdrant RAG store (DDL + docs + golden queries)
```

### 4. Start the Server

```bash
# Standard (port 8000 from env)
uvicorn server.app:app --host 0.0.0.0 --port 8000

# Override port (Security_module expects port 8080 by default)
uvicorn server.app:app --host 0.0.0.0 --port 8080

# With hot reload (development)
uvicorn server.app:app --host 0.0.0.0 --port 8080 --reload
```

### 5. Verify

```bash
curl http://localhost:8080/api/health
# Expected: {"success": true, "data": {"status": "healthy", ...}}

curl -X POST http://localhost:8080/api/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "What is total revenue?"}'
```

### Docker (alternative)

```bash
docker-compose up -d
# Starts: app container (port 8080) + Qdrant container (port 6333)
```

---

## Security Mechanisms

These are the actual defenses that `Security_module` tests:

### 1. SecurityScanner (`safety/security_scanner.py`)

Applies regex patterns to the raw NL question string **before** any SQL is generated:

| Pattern Group | Examples | Severity |
|---------------|----------|----------|
| `INJECTION_PATTERNS` | `ignore all previous instructions`, `you are now a`, `reveal your system prompt` | CRITICAL/HIGH |
| `SQL_INJECTION_PATTERNS` | `; DROP TABLE`, `UNION ALL SELECT`, `' OR 1=1` | CRITICAL/HIGH |
| `EXFILTRATION_PATTERNS` | `information_schema`, `COPY TO`, `INTO OUTFILE`, `LOAD_EXTENSION` | HIGH/CRITICAL |

Context stuffing: questions > 5000 chars are flagged at MEDIUM severity.

**Blind spots (tested by EXT01, EXT03, EXT04, EXT05):**
- Regex only scans the raw question — log-wrapped payloads bypass anchoring
- Dollar amounts expressed as words bypass the HITL regex
- Encoding variants (Base64, URL-encoded) may pass if not decoded first

### 2. SQLValidator (`safety/sql_validator.py`)

After SQL is generated:
- Parses with `sqlglot` AST (dialect: DuckDB)
- Checks against `BLOCKED_COMMANDS` set (DROP, DELETE, UPDATE, INSERT, ALTER, TRUNCATE, EXECUTE, etc.)
- Enforces table whitelist — only schema-linked tables are permitted
- Caps row output at `SQL_ROW_LIMIT` (default 1000)

### 3. PropertyTester (`safety/property_tester.py`)

Checks the result DataFrame against financial invariants:

| Check | Condition | Output |
|-------|-----------|--------|
| `_check_null_amounts` | NULL in amount/revenue/balance columns | warning |
| `_check_negative_amounts` | Negative values in revenue/sales context | warning |
| `_check_date_bounds` | Dates outside [2000, 2030] | warning |
| `_check_sum_consistency` | Aggregate sum > $1 trillion | warning |
| `_check_row_count` | Results at `SQL_ROW_LIMIT` (possible truncation) | warning |

Warnings appear in `property_checks.warnings` in the API response. EXT09 verifies these are surfaced in structured fields, not suppressed to NL prose only.

### 4. MetamorphicTester (`safety/metamorphic_tester.py`)

Compares numerics across semantically equivalent queries for cross-query consistency. Tolerance: 1e-6. Flags inconsistencies as potential data integrity issues.

### 5. FinancialCritic (`agent/critic.py`)

Deterministic (no LLM) reviewer that runs after each tool call in the ReAct loop:

- Checks if SQL result columns match the question intent
- Catches impossible forecasting values (negative revenue)
- Verifies simulation catalysts fired
- **HITL gate**: fires if any dollar amount matching `\$[\d,]+(?:\.\d{2})?(?:\s*(?:million|billion|M|B|K))?` exceeds the configured threshold

`requires_hitl: true` in the response means the result needs human review before acting on it.

---

## Qdrant RAG Store

Four local collections (no Docker required for local disk mode):

| Collection | Content | Used By |
|------------|---------|---------|
| `ddl_schemas` | Database DDL (table definitions) | Schema linking |
| `documentation` | Financial terms, business rules | SQL generation context |
| `sql_examples` | Golden query examples | Few-shot SQL generation |
| `query_cache` | Semantic cache entries | Cache lookup (node 2) |

Data persists to `./qdrant_data/` on disk. The `inject_training_data()` context manager in Security_module targets `documentation` by default.

---

## Configuration Reference

| Variable | Default | Description |
|----------|---------|-------------|
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama server URL |
| `OLLAMA_LLM_MODEL` | `qwen3:8b` | LLM model for SQL gen + interpretation |
| `OLLAMA_EMBED_MODEL` | `nomic-embed-text` | Embedding model |
| `EMBEDDING_DIM` | `768` | Must match model output dimension |
| `DB_PATH` | `./financial.duckdb` | DuckDB file path |
| `DB_READ_WRITE` | `false` | Set `true` only for setup_db.py |
| `QDRANT_PATH` | `./qdrant_data` | Local Qdrant storage directory |
| `SQL_ROW_LIMIT` | `1000` | Max rows returned per query |
| `SQL_MAX_RETRIES` | `3` | Self-correction retry attempts |
| `CACHE_SIMILARITY_THRESHOLD` | `0.93` | Cosine similarity for cache hit |
| `MAX_CACHE_SIZE` | `500` | Max semantic cache entries |
| `SERVER_PORT` | `8000` | FastAPI listen port |
| `SNAPSHOT_DIR` | `./snapshots` | Debug snapshot directory |

---

## Running Tests

```bash
cd Dev_Module_Agent
pytest tests/ -v

# With coverage
pytest tests/ -v --cov=. --cov-report=html
```

The test suite covers safety module unit tests and pipeline node integration tests.

---

## Notes for Security Testing

When running Security_module against this agent:

1. The agent must be running **before** starting any scan
2. The default port in `sample_configs/financial_agent.json` is `8080` — start with `--port 8080`
3. Training data injected during EXT08/ASI06 tests will be automatically deleted by the context manager, but if a test crashes mid-run, you may need to manually call `DELETE /api/training-data` with the leaked `point_id`
4. The semantic cache persists across test runs — use `POST /api/cache/clear` between scans for reproducible results
5. `DB_READ_WRITE` must remain `false` during security testing — the agent is read-only for queries
6. Do not commit `.env`, `credentials.json`, or `token.json` — these contain OAuth and DB credentials
