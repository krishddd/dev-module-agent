# Local SQL Financial Agent — Implementation Plan

Build a **fully local**, **Vanna AI-inspired** SQL financial agent using Ollama (LLM), Qdrant (vector DB), DuckDB (financial data), LangGraph (orchestration), and FastAPI (API server). All development in `Dev_Module_Agent/`.

## Architecture Overview

```mermaid
graph TB
    subgraph "User Layer"
        UI[Chat UI — Flask/HTML]
        API[FastAPI Server]
    end

    subgraph "Orchestration Layer"
        LG[LangGraph Pipeline]
        SEC[Security Scanner]
        VAL[SQL Validator]
        PROP[Property Tester]
        META[Metamorphic Tester]
        SNAP[Time-Travel Snapshots]
    end

    subgraph "Core Agent"
        AGENT[FinancialSQLAgent]
        RAG[RAG Retriever]
        TRAIN[Training Engine]
    end

    subgraph "Infrastructure"
        OLLAMA[Ollama — qwen2.5:14b]
        QDRANT[Qdrant Vector DB]
        DUCK[DuckDB Financial DB]
    end

    UI --> API --> LG
    LG --> SEC --> AGENT
    AGENT --> VAL --> DUCK
    DUCK --> PROP --> META --> SNAP
    AGENT --> RAG --> QDRANT
    AGENT --> OLLAMA
    TRAIN --> QDRANT
```

## User Review Required

> [!IMPORTANT]
> **Database Choice**: The plan uses DuckDB (zero-config, file-based, excellent for analytics). If you need PostgreSQL/MySQL instead, let me know — only the connector changes.

> [!IMPORTANT]
> **Ollama Model**: Plan targets `qwen2.5:14b` for SQL generation and `nomic-embed-text` for embeddings. Confirm these are pulled on your machine, or specify alternatives.

> [!WARNING]
> **Qdrant Deployment**: Plan uses Docker for Qdrant (`docker run -d -p 6333:6333 qdrant/qdrant`). If Docker is not available on your dev machine, we can use `qdrant-client` in-memory mode instead (no persistence across restarts but zero setup).

> [!IMPORTANT]
> **Development vs Remote**: All code will be built in `Dev_Module_Agent/`. You mentioned testing/running on a remote instance — confirm if that instance has Ollama + Qdrant already, or if we need Docker Compose for the full stack deployment.

---

## Proposed Changes

### Component 1: Project Structure & Dependencies

#### [NEW] Project directory layout

```
Dev_Module_Agent/
├── sql_financial_agent_guide.html     # (existing reference)
├── requirements.txt                    # All Python dependencies
├── docker-compose.yml                  # Qdrant + optional services
├── .env                                # Configuration (ports, models)
├── setup_db.py                         # Generate sample financial DB
│
├── core/                               # Core agent engine
│   ├── __init__.py
│   ├── agent.py                        # FinancialSQLAgent class
│   ├── ollama_llm.py                   # Ollama LLM wrapper
│   ├── qdrant_store.py                 # Qdrant vector store (RAG)
│   ├── embeddings.py                   # Embedding generation via Ollama
│   └── trainer.py                      # Training pipeline (DDL, docs, SQL)
│
├── database/                           # Database connectors
│   ├── __init__.py
│   ├── connector.py                    # DuckDB/Postgres connector
│   └── schema.py                       # Schema introspection
│
├── safety/                             # Security & validation modules
│   ├── __init__.py
│   ├── sql_validator.py                # SQL parsing + command whitelist
│   ├── security_scanner.py             # OWASP prompt injection detection
│   ├── property_tester.py              # Financial invariant checks
│   └── metamorphic_tester.py           # Cross-query consistency checks
│
├── pipeline/                           # LangGraph orchestration
│   ├── __init__.py
│   ├── graph.py                        # LangGraph state graph definition
│   ├── nodes.py                        # All pipeline node functions
│   └── state.py                        # AgentState TypedDict
│
├── server/                             # API & UI
│   ├── __init__.py
│   ├── app.py                          # FastAPI application
│   ├── routes.py                       # API endpoints
│   ├── streaming.py                    # SSE streaming responses
│   └── templates/
│       └── chat.html                   # Chat UI (Plotly charts)
│
├── snapshots/                          # Time-travel debug snapshots
│
└── training_data/                      # Pre-built training corpus
    ├── ddl/
    │   └── financial_schema.sql
    ├── docs/
    │   └── financial_terms.md
    └── queries/
        └── golden_queries.json
```

#### [NEW] [requirements.txt](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/requirements.txt)

```
# Core
httpx>=0.27.0
pydantic>=2.0
python-dotenv>=1.0

# LLM
ollama>=0.4.0

# Vector Store
qdrant-client>=1.12.0

# Database
duckdb>=1.2.0
sqlalchemy>=2.0

# Orchestration
langgraph>=0.2.0
langchain-core>=0.3.0

# SQL Validation
sqlglot>=26.0

# Visualization
plotly>=6.0
pandas>=2.2

# Server
fastapi>=0.115.0
uvicorn>=0.34.0
jinja2>=3.1
sse-starlette>=2.0

# Testing
pytest>=8.0
```

#### [NEW] [docker-compose.yml](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/docker-compose.yml)

Qdrant container with persistent storage.

#### [NEW] [.env](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/.env)

All configurable parameters: Ollama host/model, Qdrant host/port, DB path, server port.

---

### Component 2: Core Agent Engine

The heart of the system — a **custom-built** agent class modeled after Vanna AI's architecture but built from scratch.

#### [NEW] [agent.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/core/agent.py)

`FinancialSQLAgent` — the main class that orchestrates:
1. **Question → RAG retrieval** (fetch relevant DDL, docs, SQL examples from Qdrant)
2. **Prompt construction** (combine retrieved context + user question)
3. **LLM call** (Ollama generates SQL)
4. **SQL execution** (run against DuckDB)
5. **Chart generation** (Plotly auto-visualization)
6. **Self-learning** (store successful Q→SQL pairs back to Qdrant)

Key methods:
| Method | Description |
|---|---|
| `generate_sql(question)` | RAG + LLM → SQL string |
| `run_sql(sql)` | Execute SQL → DataFrame |
| `ask(question)` | End-to-end: generate → validate → execute → chart |
| `train(ddl=, doc=, sql=)` | Add training data to vector store |
| `get_training_data()` | List all stored training items |
| `remove_training_data(id)` | Remove incorrect training items |

#### [NEW] [ollama_llm.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/core/ollama_llm.py)

Wraps Ollama's HTTP API (`/api/generate`, `/api/chat`) for:
- SQL generation prompts
- Chart code generation prompts
- Streaming responses
- Model health checks

#### [NEW] [qdrant_store.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/core/qdrant_store.py)

Qdrant vector store with **3 separate collections**:
| Collection | Content | Purpose |
|---|---|---|
| `ddl_schemas` | Table DDL statements | Schema context for SQL generation |
| `documentation` | Business term definitions | Domain knowledge (revenue, MoM, etc.) |
| `sql_examples` | Question→SQL pairs | Few-shot examples for the LLM |

Methods:
- `add_ddl(ddl_text)` → embed + upsert to `ddl_schemas`
- `add_documentation(doc_text)` → embed + upsert to `documentation`
- `add_sql_example(question, sql)` → embed + upsert to `sql_examples`
- `get_relevant_context(question, top_k=5)` → retrieve from all 3 collections
- `remove_item(collection, id)` → delete training item

#### [NEW] [embeddings.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/core/embeddings.py)

Uses Ollama's embedding endpoint (`/api/embed`) with `nomic-embed-text` model:
- `embed_text(text) → list[float]` — single text embedding (768 dimensions)
- `embed_batch(texts) → list[list[float]]` — batch embedding

#### [NEW] [trainer.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/core/trainer.py)

Automated training pipeline:
1. **Auto-schema training** — introspect DB → extract DDL → train
2. **Documentation training** — load `.md` files from `training_data/docs/`
3. **Golden query training** — load Q→SQL pairs from `training_data/queries/`
4. **Self-learning** — after user confirms a query is correct, auto-store the pair

---

### Component 3: Database Layer

#### [NEW] [connector.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/database/connector.py)

Database abstraction supporting:
- **DuckDB** (primary, zero-config)
- **PostgreSQL** (via SQLAlchemy — config flag)
- **SQLite** (fallback)

Methods:
- `connect(db_url)` → establish connection
- `execute(sql) → DataFrame` — run query, return pandas DataFrame
- `get_schema() → list[DDLStatement]` — introspect all tables
- `get_sample_data(table, n=5) → DataFrame` — preview rows

#### [NEW] [schema.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/database/schema.py)

Schema introspection utilities:
- Extract DDL from `information_schema` or DuckDB metadata
- Generate human-readable schema descriptions
- Detect column types, constraints, relationships

#### [NEW] [setup_db.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/setup_db.py)

Generates a **realistic financial database** with:
| Table | Rows | Description |
|---|---|---|
| `accounts` | 50 | Account names, types, currencies, balances |
| `transactions` | 50,000 | Credits/debits with dates, categories, amounts |
| `invoices` | 5,000 | Invoice records with due dates, status |
| `budgets` | 200 | Monthly budgets by department/category |
| `exchange_rates` | 3,650 | 10 years of daily FX rates (USD/EUR/GBP/INR) |

Uses `Faker` + `random` for realistic financial distributions.

---

### Component 4: Safety & Validation Modules

These wrap the agent as **guard layers** in the LangGraph pipeline.

#### [NEW] [sql_validator.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/safety/sql_validator.py)

Uses `sqlglot` to parse generated SQL and enforce:
- ✅ **Command whitelist**: Only `SELECT` allowed (block `DROP`, `DELETE`, `UPDATE`, `ALTER`, `TRUNCATE`, `INSERT`, `GRANT`)
- ✅ **Table whitelist**: Only query tables that exist in the schema
- ✅ **Column validation**: Referenced columns must exist
- ✅ **LIMIT enforcement**: Auto-add `LIMIT 1000` if missing
- ✅ **Join safety**: Reject Cartesian joins (no ON clause)
- Returns: `ValidationResult(is_valid, errors, sanitized_sql)`

#### [NEW] [security_scanner.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/safety/security_scanner.py)

OWASP-aligned prompt injection detection:
- **Pattern matching**: Detect `UNION SELECT`, comment injection (`--`, `/*`), hex encoding
- **Instruction leak detection**: Detect "ignore previous instructions", "system prompt", etc.
- **Data exfiltration patterns**: Detect attempts to dump all tables, `pg_catalog`, `information_schema` abuse
- **Encoding attacks**: Detect base64, URL-encoded, unicode-escaped payloads
- Returns: `ScanResult(is_safe, threats_detected, severity)`

#### [NEW] [property_tester.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/safety/property_tester.py)

Financial invariant validation on query results:
- Revenue values should be positive (configurable)
- Balance sheet: assets = liabilities + equity
- Sum of parts = total (e.g., category revenues should sum to total revenue)
- Date ranges should be within expected bounds
- No NULL values in critical columns (amounts, dates)
- Returns: `PropertyResult(passed, violations)`

#### [NEW] [metamorphic_tester.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/safety/metamorphic_tester.py)

Cross-query consistency (metamorphic relations):
- Q("revenue Q1") + Q("revenue Q2") ≈ Q("revenue H1")
- Q("top 5 categories by revenue") subset of Q("all categories")
- Temporal monotonicity: cumulative revenue should not decrease
- Returns: `MetamorphicResult(consistent, discrepancies)`

---

### Component 5: LangGraph Pipeline

The orchestration layer that wires everything together.

#### [NEW] [state.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/pipeline/state.py)

```python
class AgentState(TypedDict):
    question: str                    # Original user question
    messages: Annotated[list, add_messages]
    security_scan: ScanResult | None
    generated_sql: str | None
    validation_result: ValidationResult | None
    query_result: dict | None        # {df, columns, rows}
    property_check: PropertyResult | None
    metamorphic_check: MetamorphicResult | None
    chart_code: str | None
    snapshot_id: str | None
    error: str | None
    is_safe: bool
```

#### [NEW] [nodes.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/pipeline/nodes.py)

Each node is a function `(AgentState) → AgentState`:

| Node | Description | Failure → |
|---|---|---|
| `security_scan_node` | Run OWASP scanner on question | → END with error |
| `sql_generation_node` | RAG retrieval + Ollama SQL gen | → END with error |
| `sql_validation_node` | Parse + validate generated SQL | → END with error |
| `sql_execution_node` | Execute validated SQL on DuckDB | → END with error |
| `property_test_node` | Check financial invariants | → warn (non-blocking) |
| `metamorphic_test_node` | Check cross-query consistency | → warn (non-blocking) |
| `chart_generation_node` | Generate Plotly visualization | → skip (non-blocking) |
| `snapshot_node` | Save full state to disk | → skip (non-blocking) |

#### [NEW] [graph.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/pipeline/graph.py)

```mermaid
graph LR
    START --> security_scan
    security_scan -->|safe| sql_generation
    security_scan -->|unsafe| ERROR_END
    sql_generation --> sql_validation
    sql_validation -->|valid| sql_execution
    sql_validation -->|invalid| ERROR_END
    sql_execution -->|success| property_test
    sql_execution -->|error| ERROR_END
    property_test --> metamorphic_test
    metamorphic_test --> chart_generation
    chart_generation --> snapshot
    snapshot --> END
```

Compiled with `MemorySaver` checkpointer for conversation threads.

---

### Component 6: FastAPI Server

#### [NEW] [app.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/server/app.py)

FastAPI application with:
- CORS middleware
- Lifespan startup/shutdown (init agent, connect DB, init Qdrant)
- Static files serving

#### [NEW] [routes.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/server/routes.py)

| Endpoint | Method | Description |
|---|---|---|
| `POST /api/ask` | POST | Submit question → returns SQL + results + chart |
| `GET /api/ask/stream` | GET/SSE | Streaming version of ask |
| `POST /api/train` | POST | Add training data (DDL/doc/SQL) |
| `GET /api/training-data` | GET | List all training data |
| `DELETE /api/training-data/{id}` | DELETE | Remove training item |
| `GET /api/schema` | GET | Get current DB schema |
| `GET /api/health` | GET | Health check (Ollama + Qdrant + DB) |
| `GET /api/snapshots` | GET | List time-travel snapshots |
| `GET /api/snapshots/{id}` | GET | Replay a snapshot |
| `GET /` | GET | Serve chat UI |

#### [NEW] [streaming.py](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/server/streaming.py)

Server-Sent Events (SSE) streaming for real-time pipeline updates:
```
event: security_scan
data: {"status": "passed", "duration_ms": 45}

event: sql_generated  
data: {"sql": "SELECT category, SUM(amount)..."}

event: sql_validated
data: {"is_valid": true}

event: result
data: {"rows": 5, "columns": ["category", "total"]}

event: chart
data: {"plotly_json": {...}}

event: done
data: {"snapshot_id": "snap_20260328_134500"}
```

#### [NEW] [chat.html](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/server/templates/chat.html)

Premium chat UI with:
- Dark mode glassmorphism design
- Message bubbles with syntax-highlighted SQL
- Plotly chart rendering inline
- Pipeline progress indicator (shows which safety checks passed)
- Training data management panel
- Schema viewer sidebar

---

### Component 7: Training Data Corpus

#### [NEW] [financial_schema.sql](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/training_data/ddl/financial_schema.sql)

Complete DDL for all 5 financial tables with comments explaining each column.

#### [NEW] [financial_terms.md](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/training_data/docs/financial_terms.md)

Business glossary:
- Revenue, Net Profit, Gross Margin, EBITDA
- MoM Growth, YoY Growth, CAGR
- Accounts Receivable/Payable, Working Capital
- Budget Variance, Burn Rate

#### [NEW] [golden_queries.json](file:///c:/Users/hp/Downloads/AI_Testing_Suites/Dev_Module_Agent/training_data/queries/golden_queries.json)

30+ curated question→SQL pairs for financial analysis.

---

## Open Questions

> [!IMPORTANT]
> **Q1: Docker availability on dev machine?** — Qdrant needs Docker. If not available, I'll use in-memory mode with persistence to disk via `qdrant-client` local mode (no Docker needed, slightly different setup).

> [!IMPORTANT]
> **Q2: Ollama models already pulled?** — Do you have `qwen2.5:14b` and `nomic-embed-text` already? If not, what models are available? (Run `ollama list` to check.)

> [!NOTE]
> **Q3: Remote instance setup** — You mentioned testing on a remote instance. Should I include a `docker-compose.yml` that bundles the entire stack (Qdrant + FastAPI app) for easy deployment to the remote machine?

> [!NOTE]
> **Q4: Chat UI complexity** — The plan includes a premium chat UI. Should this be a simple functional interface, or do you want the full glassmorphism dark-mode treatment with animations?

---

## Verification Plan

### Automated Tests

1. **Unit tests** for each safety module:
   ```bash
   pytest tests/ -v
   ```
   - SQL validator: test blocked commands, table whitelist, LIMIT enforcement
   - Security scanner: test known injection patterns
   - Property tester: test financial invariant checks

2. **Integration test** for the full pipeline:
   ```bash
   python -m pytest tests/test_pipeline.py -v
   ```
   - End-to-end: question → SQL → validation → execution → chart

3. **Health check** endpoint:
   ```bash
   curl http://localhost:8000/api/health
   ```
   - Verify Ollama, Qdrant, DuckDB all responding

### Manual Verification

1. **Open chat UI** at `http://localhost:8000`
2. **Ask test questions**:
   - "What is total revenue by category this quarter?"
   - "Show me top 5 accounts by transaction volume"
   - "What is the month-over-month revenue growth?"
3. **Verify charts** render correctly with Plotly
4. **Test security**: attempt prompt injection and verify it's blocked
5. **Test self-learning**: correct a wrong query and verify it improves

### Browser Recording

- Record a demo of the chat UI answering financial questions with charts
