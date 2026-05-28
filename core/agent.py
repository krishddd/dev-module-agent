"""
Financial SQL Agent — Core
==========================
Orchestrates: RAG retrieval → LLM SQL generation → execution → charting.
Supports self-learning from corrections.
"""
import logging, json, os
from typing import Optional
from datetime import datetime
from core.ollama_llm import OllamaLLM
from core.qdrant_store import QdrantStore
from core.embeddings import OllamaEmbeddings
from database.connector import DatabaseConnector

logger = logging.getLogger(__name__)


class FinancialSQLAgent:
    """Vanna-inspired RAG SQL agent for financial databases."""

    def __init__(
        self,
        db: Optional[DatabaseConnector] = None,
        store: Optional[QdrantStore] = None,
        llm: Optional[OllamaLLM] = None,
        embeddings: Optional[OllamaEmbeddings] = None,
    ):
        self.embeddings = embeddings or OllamaEmbeddings()
        self.store = store or QdrantStore(embeddings=self.embeddings)
        self.llm = llm or OllamaLLM()
        self.db = db or DatabaseConnector()
        logger.info("FinancialSQLAgent initialized")

    def generate_sql(self, question: str, schema_links: dict = None) -> str:
        """Generate SQL from natural language using RAG context and optional schema links."""
        ctx = self.store.get_relevant_context(question)

        # Get dialect info for dialect-aware SQL generation
        dialect_display = self.db.get_dialect_display()

        try:
            sql = self.llm.generate_sql(
                question=question,
                schema_context=ctx.format_schema(),
                doc_context=ctx.format_documentation(),
                sql_examples=ctx.format_sql_examples(),
                schema_links=schema_links,
                dialect_display=dialect_display,
            )
        except (ConnectionError, Exception) as exc:
            error_str = str(exc).lower()
            if "not reachable" in error_str or "connect" in error_str or "refused" in error_str:
                raise ConnectionError(
                    f"LLM service unavailable — cannot generate SQL. "
                    f"Ensure Ollama is running at {self.llm.host} with model '{self.llm.model}' loaded. "
                    f"Question was: {question[:100]}"
                ) from exc
            raise

        logger.info(f"Generated SQL for: {question[:60]}...")
        return sql

    def run_sql(self, sql: str):
        """Execute SQL and return DataFrame."""
        import pandas as pd
        return self.db.execute_safe(sql)

    def ask(self, question: str) -> dict:
        """Full pipeline: question -> SQL -> execute -> chart code.

        DEPRECATED: Use FinancialPipeline.run(question) for validated execution
        with security scanning, SQL validation, and property testing.
        """
        import warnings
        warnings.warn(
            "agent.ask() bypasses safety pipeline. Use FinancialPipeline.run() instead.",
            DeprecationWarning, stacklevel=2)

        from safety.security_scanner import SecurityScanner
        from safety.sql_validator import SQLValidator

        result = {
            "question": question,
            "sql": None,
            "dataframe": None,
            "chart_code": None,
            "rows": 0,
            "columns": [],
            "error": None,
            "timestamp": datetime.utcnow().isoformat(),
        }
        try:
            scan = SecurityScanner().scan(question)
            if not scan.is_safe:
                result["error"] = f"Security threat: {', '.join(scan.threats)}"
                return result

            sql = self.generate_sql(question)
            result["sql"] = sql

            validator = SQLValidator(allowed_tables=self.db.get_tables())
            val = validator.validate(sql)
            if not val.is_valid:
                result["error"] = f"SQL validation failed: {', '.join(val.errors)}"
                return result
            sql = val.sanitized_sql

            df = self.run_sql(sql)
            result["dataframe"] = df
            result["rows"] = len(df)
            result["columns"] = list(df.columns)

            if len(df) > 0 and len(df.columns) >= 2:
                try:
                    chart_code = self.llm.generate_chart_code(
                        question=question,
                        sql=sql,
                        columns=list(df.columns),
                        sample_data=df.head(5).to_string(),
                    )
                    result["chart_code"] = chart_code
                except Exception as e:
                    logger.warning(f"Chart generation failed: {e}")
        except Exception as e:
            result["error"] = str(e)
            logger.error(f"Ask failed: {e}")
        return result

    # ---- Training ----

    def train_ddl(self, ddl: str, table_name: str = "") -> str:
        return self.store.add_ddl(ddl, table_name)

    def train_documentation(self, doc: str, topic: str = "") -> str:
        return self.store.add_documentation(doc, topic)

    def train_sql(self, question: str, sql: str) -> str:
        return self.store.add_sql_example(question, sql)

    def auto_train_schema(self):
        """Auto-train from database schema introspection."""
        ddl_map = self.db.get_all_ddl()
        count = 0
        for table_name, ddl in ddl_map.items():
            self.store.add_ddl(ddl, table_name)
            count += 1
        logger.info(f"Auto-trained {count} table schemas")
        return count

    def learn_from_correction(self, question: str, correct_sql: str):
        """Self-learning: store a corrected Q→SQL pair."""
        self.store.add_sql_example(question, correct_sql)
        logger.info(f"Learned correction for: {question[:60]}")

    def get_training_data(self) -> dict:
        return self.store.get_training_data()

    def remove_training_data(self, collection: str, point_id: str) -> bool:
        return self.store.remove_training_data(collection, point_id)

    # ---- Health ----

    def health_check(self) -> dict:
        return {
            "agent": "FinancialSQLAgent",
            "llm": self.llm.health_check(),
            "embeddings": self.embeddings.health_check(),
            "vector_store": self.store.health_check(),
            "database": self.db.health_check(),
        }
