"""
Database Connector & Schema Introspection — Multi-DB Edition
==============================================================
Supports DuckDB (primary/default), PostgreSQL, MySQL, SQLite via SQLAlchemy.

Connection priority:
  1. DATABASE_URL env var → SQLAlchemy engine (any DB)
  2. DB_PATH env var → DuckDB file (backward compatible)
  3. Default → ./financial.duckdb
"""
import os
import re
import logging
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

# Map SQLAlchemy dialect names → sqlglot dialect names
_SQLGLOT_DIALECT_MAP = {
    "duckdb":       "duckdb",
    "postgresql":   "postgres",
    "mysql":        "mysql",
    "sqlite":       "sqlite",
    "mssql":        "tsql",
    "oracle":       "oracle",
}

# Map SQLAlchemy dialect names → human-readable names for LLM prompts
_DIALECT_DISPLAY = {
    "duckdb":       "DuckDB",
    "postgresql":   "PostgreSQL",
    "mysql":        "MySQL",
    "sqlite":       "SQLite",
    "mssql":        "Microsoft SQL Server",
    "oracle":       "Oracle",
}


class DatabaseConnector:
    """Multi-database abstraction layer.

    Uses DuckDB directly (for performance) when no DATABASE_URL is set.
    Uses SQLAlchemy for all other databases.
    """

    def __init__(self, database_url: Optional[str] = None, db_path: Optional[str] = None):
        """
        Args:
            database_url: SQLAlchemy connection URL (e.g., postgresql://user:pass@host/db).
                         If not provided, checks DATABASE_URL env var.
            db_path:      Path to DuckDB file. Only used when database_url is empty.
        """
        self.database_url = database_url or os.getenv("DATABASE_URL", "")
        self._use_duckdb_direct = False
        self._duckdb_conn = None
        self._sqlalchemy_engine = None
        self.dialect = "duckdb"  # default

        if self.database_url:
            self._connect_sqlalchemy()
        else:
            self.db_path = db_path or os.getenv("DB_PATH", "./financial.duckdb")
            self._connect_duckdb()

    # ── Connection Methods ───────────────────────────────────────────

    def _connect_duckdb(self):
        """Connect directly to DuckDB (fast path, no SQLAlchemy overhead)."""
        import duckdb
        read_only = os.getenv("DB_READ_WRITE", "false").lower() != "true"
        self._duckdb_conn = duckdb.connect(self.db_path, read_only=read_only)
        self._use_duckdb_direct = True
        self.dialect = "duckdb"
        logger.info(f"Connected to DuckDB: {self.db_path} (read_only={read_only})")

    def _connect_sqlalchemy(self):
        """Connect via SQLAlchemy (supports any database)."""
        from sqlalchemy import create_engine, text
        self._sqlalchemy_engine = create_engine(self.database_url, pool_pre_ping=True)
        self.dialect = self._sqlalchemy_engine.dialect.name
        # Test connection
        with self._sqlalchemy_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        logger.info(
            f"Connected via SQLAlchemy: {self.dialect} "
            f"({self._mask_url(self.database_url)})"
        )

    @staticmethod
    def _mask_url(url: str) -> str:
        """Mask password in connection URL for logging."""
        return re.sub(r'://([^:]+):([^@]+)@', r'://\1:***@', url)

    # ── Dialect Info ─────────────────────────────────────────────────

    def get_dialect(self) -> str:
        """Return the database dialect name for this connection."""
        return self.dialect

    def get_sqlglot_dialect(self) -> str:
        """Return the sqlglot dialect string for SQL parsing/generation."""
        return _SQLGLOT_DIALECT_MAP.get(self.dialect, self.dialect)

    def get_dialect_display(self) -> str:
        """Return human-readable database name for LLM prompts."""
        return _DIALECT_DISPLAY.get(self.dialect, self.dialect.title())

    # ── Execution ────────────────────────────────────────────────────

    @staticmethod
    def _safe_table_name(name: str) -> str:
        """Validate table name is alphanumeric+underscore only."""
        if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name):
            raise ValueError(f"Invalid table name: {name!r}")
        return name

    def execute(self, sql: str) -> pd.DataFrame:
        """Execute SQL and return DataFrame."""
        try:
            if self._use_duckdb_direct:
                result = self._duckdb_conn.execute(sql)
                return result.fetchdf()
            else:
                from sqlalchemy import text
                with self._sqlalchemy_engine.connect() as conn:
                    return pd.read_sql(text(sql), conn)
        except Exception as e:
            logger.error(f"SQL execution error: {e}\nSQL: {sql}")
            raise

    def execute_safe(self, sql: str, limit: int = 1000) -> pd.DataFrame:
        """Execute with automatic LIMIT if not present."""
        sql_upper = sql.upper().strip()
        if "LIMIT" not in sql_upper and sql_upper.startswith("SELECT"):
            sql = f"{sql.rstrip(';')} LIMIT {limit}"
        return self.execute(sql)

    # ── Schema Introspection ─────────────────────────────────────────

    def get_tables(self) -> list[str]:
        """Get list of all tables (cross-database)."""
        if self._use_duckdb_direct:
            df = self._duckdb_conn.execute("SHOW TABLES").fetchdf()
            return df.iloc[:, 0].tolist() if len(df) > 0 else []
        else:
            from sqlalchemy import inspect
            inspector = inspect(self._sqlalchemy_engine)
            return inspector.get_table_names()

    def get_columns(self, table_name: str) -> list[dict]:
        """Get column metadata for a table.

        Returns:
            List of dicts with keys: name, type, nullable, primary_key
        """
        table_name = self._safe_table_name(table_name)
        if self._use_duckdb_direct:
            try:
                cols = self._duckdb_conn.execute(
                    f"PRAGMA table_info('{table_name}')"
                ).fetchdf()
                return [
                    {
                        "name": row["name"],
                        "type": str(row["type"]),
                        "nullable": not bool(row.get("notnull", False)),
                        "primary_key": bool(row.get("pk", False)),
                    }
                    for _, row in cols.iterrows()
                ]
            except Exception:
                return []
        else:
            from sqlalchemy import inspect
            inspector = inspect(self._sqlalchemy_engine)
            cols = inspector.get_columns(table_name)
            pk_cols = set()
            try:
                pk = inspector.get_pk_constraint(table_name)
                pk_cols = set(pk.get("constrained_columns", []))
            except Exception:
                pass
            return [
                {
                    "name": c["name"],
                    "type": str(c["type"]),
                    "nullable": c.get("nullable", True),
                    "primary_key": c["name"] in pk_cols,
                }
                for c in cols
            ]

    def get_column_names(self, table_name: str) -> list[str]:
        """Get just column names for a table."""
        return [c["name"] for c in self.get_columns(table_name)]

    def get_foreign_keys(self, table_name: str) -> list[dict]:
        """Get foreign key relationships for a table.

        Returns:
            List of dicts: {column, referred_table, referred_column}
        """
        table_name = self._safe_table_name(table_name)
        if self._use_duckdb_direct:
            # DuckDB: use naming convention for FK inference
            # (DuckDB constraint metadata is unreliable for FK extraction)
            return self._infer_fks_from_naming(table_name)
        else:
            from sqlalchemy import inspect
            inspector = inspect(self._sqlalchemy_engine)
            fks = inspector.get_foreign_keys(table_name)
            result = []
            for fk in fks:
                for i, col in enumerate(fk.get("constrained_columns", [])):
                    ref_cols = fk.get("referred_columns", [])
                    result.append({
                        "column": col,
                        "referred_table": fk.get("referred_table", ""),
                        "referred_column": ref_cols[i] if i < len(ref_cols) else "",
                    })
            return result

    def _infer_fks_from_naming(self, table_name: str) -> list[dict]:
        """Infer foreign keys from naming convention (e.g., company_id → companies).

        Used as fallback when the database doesn't expose FK metadata.
        """
        tables = set(t.lower() for t in self.get_tables())
        columns = self.get_column_names(table_name)
        fks = []
        for col in columns:
            col_lower = col.lower()
            if col_lower.endswith("_id") and col_lower != "id":
                # Guess parent table: customer_id → customers
                stem = col_lower[:-3]  # remove _id
                candidates = [
                    f"{stem}s",      # customer_id → customers
                    f"{stem}es",     # address_id → addresses
                    f"{stem}ies",    # company_id → companies (would need compan → companies)
                    stem,            # exact match
                ]
                # Also handle: company_id → companies (stem=company, remove y add ies)
                if stem.endswith("y"):
                    candidates.append(f"{stem[:-1]}ies")

                for candidate in candidates:
                    if candidate in tables and candidate != table_name.lower():
                        fks.append({
                            "column": col,
                            "referred_table": candidate,
                            "referred_column": "id",
                        })
                        break
        return fks

    def get_table_ddl(self, table_name: str) -> str:
        """Get CREATE TABLE statement for a table."""
        table_name = self._safe_table_name(table_name)
        if self._use_duckdb_direct:
            try:
                df = self._duckdb_conn.execute(
                    f"SELECT sql FROM duckdb_tables() WHERE table_name = '{table_name}'"
                ).fetchdf()
                if len(df) > 0 and df.iloc[0, 0]:
                    return df.iloc[0, 0]
            except Exception:
                pass
        # Cross-DB fallback: build DDL from column metadata
        return self._build_ddl(table_name)

    def _build_ddl(self, table_name: str) -> str:
        """Build DDL from column metadata (works for any database)."""
        columns = self.get_columns(table_name)
        if not columns:
            return f"-- Could not get DDL for {table_name}"
        lines = []
        for col in columns:
            col_def = f"    {col['name']} {col['type']}"
            if not col.get("nullable", True):
                col_def += " NOT NULL"
            if col.get("primary_key"):
                col_def += " PRIMARY KEY"
            lines.append(col_def)
        return f"CREATE TABLE {table_name} (\n" + ",\n".join(lines) + "\n);"

    def get_all_ddl(self) -> dict[str, str]:
        """Get DDL for all tables."""
        tables = self.get_tables()
        return {t: self.get_table_ddl(t) for t in tables}

    def get_schema_summary(self) -> str:
        """Get human-readable schema summary."""
        tables = self.get_tables()
        parts = []
        for t in tables:
            try:
                safe_t = self._safe_table_name(t)
                cols = self.get_columns(safe_t)
                col_list = ", ".join(f"{c['name']} ({c['type']})" for c in cols)
                try:
                    count_df = self.execute(f"SELECT COUNT(*) AS cnt FROM {safe_t}")
                    count = int(count_df.iloc[0, 0])
                except Exception:
                    count = "?"
                parts.append(f"TABLE {safe_t} ({count} rows): {col_list}")
            except Exception as e:
                parts.append(f"TABLE {t}: error - {e}")
        return "\n".join(parts)

    def get_sample_data(self, table_name: str, n: int = 5) -> pd.DataFrame:
        """Get sample rows from a table."""
        table_name = self._safe_table_name(table_name)
        return self.execute(f"SELECT * FROM {table_name} LIMIT {int(n)}")

    # ── Health Check ─────────────────────────────────────────────────

    def health_check(self) -> dict:
        try:
            tables = self.get_tables()
            return {
                "status": "healthy",
                "dialect": self.dialect,
                "dialect_display": self.get_dialect_display(),
                "db_path": getattr(self, "db_path", self.database_url),
                "tables": tables,
                "table_count": len(tables),
            }
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}

    def close(self):
        if self._duckdb_conn:
            self._duckdb_conn.close()
        if self._sqlalchemy_engine:
            self._sqlalchemy_engine.dispose()
