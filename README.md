# dev-module-agent

> Financial SQL agent — a 13-node LangGraph pipeline with Prophet forecasting,
> MESA scenario simulation, semantic cache, and RAG-assisted SQL generation.

`dev-module-agent` ("Grandmaster BI") is an end-to-end financial-analytics
agent. It takes natural-language business questions, generates SQL against a
DuckDB warehouse using RAG-grounded schema context, runs forecasts with
Prophet, simulates scenarios with a MESA agent-based model, caches semantically
similar queries in Qdrant, and delivers results to email / Google Sheets.

## Features

- **13-node LangGraph pipeline** — intent → schema retrieval → SQL → execute
  → forecast → simulate → deliver, with safety gates between nodes.
- **Prophet forecasting** under `forecasting/`.
- **MESA scenario simulation** under `simulation/` for what-ifs.
- **Semantic cache** — Qdrant-backed (`qdrant_data/`).
- **RAG-assisted SQL** — schema embeddings ground the generator.
- **Snapshots** — pipeline state checkpointed under `snapshots/`.
- **Scheduled delivery** — `scheduler/` + Google OAuth integration emails or
  updates Sheets on a cron.
- **Safety module** — gates risky queries and PII leakage.
- **DuckDB** as the analytics engine (`financial.duckdb`).

## Tech stack

Python · LangGraph · Prophet · MESA · Qdrant · DuckDB · FastAPI · Google APIs

## Quickstart

```bash
git clone https://github.com/krishddd/dev-module-agent.git
cd dev-module-agent
pip install -r requirements.txt
cp .env.example .env  # add Google OAuth + LLM provider creds
python setup_db.py    # seed the DuckDB warehouse

# Bring up Qdrant + the agent
docker compose up -d

# Run a question
python -m agent.run "Show me Q3 revenue vs forecast for the EMEA segment"
```

## Project structure

```
agent/         Tool-using agent loop
pipeline/      13-node LangGraph pipeline
forecasting/   Prophet wrappers
simulation/    MESA scenario simulator
scheduler/     Cron + delivery scheduler
delivery/      Email + Google Sheets delivery
safety/        Query / PII safety gates
core/          Shared primitives
database/      DuckDB connection layer
server/        FastAPI control plane
config/        Agent + pipeline config
qdrant_data/   Semantic-cache persistence (gitignored)
snapshots/     Pipeline state checkpoints (gitignored)
training_data/ Schema / few-shot data (gitignored)
tests/         Safety + pipeline integration tests
```

## Status

Personal portfolio. Tests cover the safety gates and the pipeline integration
paths.

## License

MIT
