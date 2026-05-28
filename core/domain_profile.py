"""
Domain Profile Generator — Auto-Discovery Engine
===================================================
Replaces ALL hardcoded domain knowledge (financial keywords, table hints,
FK maps, core tables) with dynamic schema introspection.

Generated once at startup, cached, and injected into SchemaLinker,
Planner, Forecaster, and Simulator.
"""
import logging
import re
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


# Common date/time type patterns across databases
_DATE_TYPE_PATTERNS = re.compile(
    r"(?:DATE|TIMESTAMP|DATETIME|TIME)", re.IGNORECASE
)

# Common numeric type patterns across databases
_NUMERIC_TYPE_PATTERNS = re.compile(
    r"(?:INT|FLOAT|DOUBLE|DECIMAL|NUMERIC|REAL|BIGINT|SMALLINT|MONEY|NUMBER)",
    re.IGNORECASE,
)

# Column name patterns that suggest a date/time column
_DATE_NAME_PATTERNS = re.compile(
    r"(?:_date|_time|_at|_on|created|updated|modified|timestamp|period|month|year|day)",
    re.IGNORECASE,
)

# Column name patterns that suggest a numeric measure column
_MEASURE_NAME_PATTERNS = re.compile(
    r"(?:amount|total|balance|price|cost|rate|quantity|count|sum|value|payment|"
    r"revenue|expense|salary|fee|charge|profit|loss|debit|credit|weight|score)",
    re.IGNORECASE,
)


@dataclass
class DomainProfile:
    """Auto-generated profile of the connected database.

    Contains everything the pipeline needs to work with any database
    without hardcoded domain knowledge.
    """
    dialect: str = ""                                         # "duckdb" | "postgresql" | "mysql"
    dialect_display: str = ""                                 # "DuckDB" | "PostgreSQL"
    tables: list[str] = field(default_factory=list)           # All table names
    table_columns: dict[str, list[str]] = field(default_factory=dict)  # {table: [col_names]}
    column_types: dict[str, dict] = field(default_factory=dict)        # {table: {col: type_str}}
    foreign_keys: dict[str, list[dict]] = field(default_factory=dict)  # {table: [{col, ref_table, ref_col}]}

    # Auto-discovered patterns
    dimension_tables: list[str] = field(default_factory=list)  # Lookup/dimension tables
    fact_tables: list[str] = field(default_factory=list)       # Transaction/fact tables
    time_columns: dict[str, list[str]] = field(default_factory=dict)   # {table: [date cols]}
    numeric_columns: dict[str, list[str]] = field(default_factory=dict)  # {table: [numeric cols]}

    # Auto-generated domain intelligence (replaces hardcoded maps)
    domain_keywords: dict[str, list[str]] = field(default_factory=dict)  # {keyword_group: [keywords]}
    dimension_hints: dict[str, str] = field(default_factory=dict)        # {keyword: table_name}
    fk_parent_map: dict[str, tuple] = field(default_factory=dict)        # {fk_col: (parent_table, keyword|None)}
    core_tables: list[str] = field(default_factory=list)                 # Most-connected fact tables

    # Time-series for Prophet forecasting
    time_series_metrics: dict[str, str] = field(default_factory=dict)   # {metric_name: SQL}
    has_time_series: bool = False

    # Human-readable summary for LLM prompts
    domain_description: str = ""
    table_count: int = 0

    def to_dict(self) -> dict:
        return {
            "dialect": self.dialect,
            "table_count": self.table_count,
            "dimension_tables": self.dimension_tables,
            "fact_tables": self.fact_tables,
            "has_time_series": self.has_time_series,
            "time_series_metrics": list(self.time_series_metrics.keys()),
            "domain_description": self.domain_description,
        }


class DomainProfileGenerator:
    """Generates a DomainProfile by introspecting the connected database.

    Usage:
        generator = DomainProfileGenerator(db_connector)
        profile = generator.generate()
    """

    def __init__(self, db):
        """
        Args:
            db: DatabaseConnector instance (any dialect).
        """
        self.db = db

    def generate(self) -> DomainProfile:
        """Run full schema introspection and return a DomainProfile."""
        profile = DomainProfile()
        profile.dialect = self.db.get_dialect()
        profile.dialect_display = self.db.get_dialect_display()

        # Step 1: Discover all tables and columns
        self._discover_schema(profile)

        # Step 2: Discover foreign keys
        self._discover_foreign_keys(profile)

        # Step 3: Classify tables (dimension vs fact)
        self._classify_tables(profile)

        # Step 4: Build domain keywords from table/column names
        self._build_domain_keywords(profile)

        # Step 5: Build dimension hints (keyword → table)
        self._build_dimension_hints(profile)

        # Step 6: Build FK parent map (replaces hardcoded _FK_TO_PARENT)
        self._build_fk_parent_map(profile)

        # Step 7: Identify core tables (most connected)
        self._identify_core_tables(profile)

        # Step 8: Discover time-series metrics for Prophet
        self._discover_time_series(profile)

        # Step 9: Generate domain description
        self._build_description(profile)

        logger.info(
            f"DomainProfile generated: {profile.table_count} tables, "
            f"{len(profile.fact_tables)} fact, {len(profile.dimension_tables)} dimension, "
            f"{len(profile.time_series_metrics)} time-series metrics, "
            f"dialect={profile.dialect}"
        )
        return profile

    # ── Step 1: Schema Discovery ─────────────────────────────────────

    def _discover_schema(self, profile: DomainProfile):
        """Discover all tables, columns, and their types."""
        profile.tables = self.db.get_tables()
        profile.table_count = len(profile.tables)

        for table in profile.tables:
            try:
                columns = self.db.get_columns(table)
                col_names = [c["name"] for c in columns]
                col_types = {c["name"]: str(c["type"]) for c in columns}

                profile.table_columns[table] = col_names
                profile.column_types[table] = col_types

                # Classify columns by type
                time_cols = []
                numeric_cols = []
                for c in columns:
                    type_str = str(c["type"])
                    name = c["name"]
                    is_date = bool(_DATE_TYPE_PATTERNS.search(type_str)) or bool(
                        _DATE_NAME_PATTERNS.search(name)
                    )
                    is_numeric = bool(_NUMERIC_TYPE_PATTERNS.search(type_str))

                    if is_date:
                        time_cols.append(name)
                    if is_numeric and not name.lower().endswith("_id") and name.lower() != "id":
                        numeric_cols.append(name)

                if time_cols:
                    profile.time_columns[table] = time_cols
                if numeric_cols:
                    profile.numeric_columns[table] = numeric_cols

            except Exception as exc:
                logger.warning(f"Could not introspect table '{table}': {exc}")

    # ── Step 2: Foreign Key Discovery ────────────────────────────────

    def _discover_foreign_keys(self, profile: DomainProfile):
        """Discover foreign key relationships for all tables."""
        for table in profile.tables:
            try:
                fks = self.db.get_foreign_keys(table)
                if fks:
                    profile.foreign_keys[table] = fks
            except Exception as exc:
                logger.debug(f"FK discovery failed for '{table}': {exc}")

    # ── Step 3: Table Classification ─────────────────────────────────

    def _classify_tables(self, profile: DomainProfile):
        """Classify tables as dimension (lookup) or fact (transaction)."""
        # Count FK references to each table (fan-in)
        fk_fan_in: dict[str, int] = {t: 0 for t in profile.tables}
        for table, fks in profile.foreign_keys.items():
            for fk in fks:
                ref = fk.get("referred_table", "")
                if ref in fk_fan_in:
                    fk_fan_in[ref] += 1

        for table in profile.tables:
            col_count = len(profile.table_columns.get(table, []))
            has_dates = table in profile.time_columns
            has_numerics = table in profile.numeric_columns
            fk_out_count = len(profile.foreign_keys.get(table, []))
            fan_in = fk_fan_in.get(table, 0)

            # Dimension: referenced by many, few columns, few FKs out
            if fan_in >= 2 and col_count <= 10 and fk_out_count <= 2:
                profile.dimension_tables.append(table)
            # Fact: has dates + numerics + FKs out
            elif has_dates and has_numerics and (fk_out_count >= 1 or col_count >= 5):
                profile.fact_tables.append(table)
            # Also classify as fact if it has many columns with dates and numerics
            elif has_dates and has_numerics and col_count >= 4:
                profile.fact_tables.append(table)

    # ── Step 4: Domain Keywords ──────────────────────────────────────

    def _build_domain_keywords(self, profile: DomainProfile):
        """Build domain keyword map from table and column names.

        Replaces hardcoded _DOMAIN_AFFINITIES.
        """
        # Tokenize table and column names
        table_keywords: dict[str, list[str]] = {}
        for table in profile.tables:
            tokens = self._tokenize(table)
            # Also include column name tokens
            col_tokens = set()
            for col in profile.table_columns.get(table, []):
                col_tokens.update(self._tokenize(col))

            # The "affinity keywords" for this table are its name tokens
            # plus its column name tokens
            all_keywords = list(set(tokens) | col_tokens)
            # Filter out very short or very common tokens
            all_keywords = [k for k in all_keywords if len(k) > 2 and k not in {
                "id", "the", "and", "for", "date", "name", "type", "status",
                "created", "updated", "amount", "total", "description",
            }]
            if all_keywords:
                table_keywords[table] = all_keywords

        profile.domain_keywords = table_keywords

    # ── Step 5: Dimension Hints ──────────────────────────────────────

    def _build_dimension_hints(self, profile: DomainProfile):
        """Build keyword → dimension table map.

        Replaces hardcoded _DIMENSION_HINTS.
        """
        for table in profile.dimension_tables:
            tokens = self._tokenize(table)
            for token in tokens:
                if len(token) > 2:
                    # Map singular form to table: "department" → "departments"
                    profile.dimension_hints[token] = table
                    # Also map without trailing 's' for singular detection
                    if token.endswith("s") and len(token) > 3:
                        profile.dimension_hints[token[:-1]] = table
                    if token.endswith("ies") and len(token) > 4:
                        profile.dimension_hints[token[:-3] + "y"] = table

        # Also add all dimension tables by their full name
        for table in profile.dimension_tables:
            profile.dimension_hints[table] = table

    # ── Step 6: FK Parent Map ────────────────────────────────────────

    def _build_fk_parent_map(self, profile: DomainProfile):
        """Build FK column → parent table map.

        Replaces hardcoded _FK_TO_PARENT.
        Each entry: {fk_col: (parent_table, dimension_keyword_or_None)}

        If dimension_keyword is None, the parent is always included.
        If set, the parent is only included when the keyword appears in the question.
        """
        # Collect all unique FK columns across all tables
        seen_fk_cols: dict[str, str] = {}  # {fk_col: parent_table}
        for table, fks in profile.foreign_keys.items():
            for fk in fks:
                col = fk["column"].lower()
                parent = fk.get("referred_table", "")
                if parent and col not in seen_fk_cols:
                    seen_fk_cols[col] = parent

        # Build the map with keyword gating
        for fk_col, parent in seen_fk_cols.items():
            # Check if parent is a dimension table
            if parent in profile.dimension_tables:
                # Find the best keyword for this dimension table
                keyword = None
                tokens = self._tokenize(parent)
                for token in tokens:
                    if len(token) > 2:
                        # Use singular form as the keyword
                        if token.endswith("s") and len(token) > 3:
                            keyword = token[:-1]
                        else:
                            keyword = token
                        break
                profile.fk_parent_map[fk_col] = (parent, keyword)
            else:
                # Non-dimension parent: always include (no keyword gating)
                profile.fk_parent_map[fk_col] = (parent, None)

    # ── Step 7: Core Tables ──────────────────────────────────────────

    def _identify_core_tables(self, profile: DomainProfile):
        """Identify the most-connected/important tables.

        Replaces hardcoded _CORE_TABLES.
        Used for low-confidence schema broadening.
        """
        # Score each table by connectivity + size indicators
        scores: dict[str, float] = {}
        for table in profile.tables:
            col_count = len(profile.table_columns.get(table, []))
            fk_out = len(profile.foreign_keys.get(table, []))

            # Count FK fan-in
            fk_in = 0
            for _, fks in profile.foreign_keys.items():
                for fk in fks:
                    if fk.get("referred_table") == table:
                        fk_in += 1

            # Prefer fact tables with many relationships
            is_fact = 1.5 if table in profile.fact_tables else 1.0
            scores[table] = (fk_out + fk_in + col_count * 0.1) * is_fact

        # Top-6 most connected tables
        sorted_tables = sorted(scores, key=lambda t: scores[t], reverse=True)
        profile.core_tables = sorted_tables[:6]

    # ── Step 8: Time-Series Discovery ────────────────────────────────

    def _discover_time_series(self, profile: DomainProfile):
        """Auto-discover time-series metrics for Prophet forecasting.

        Generates SQL extraction queries for every (table, date_col, numeric_col)
        triple that has enough data.

        Replaces hardcoded _EXTRACTION_QUERIES.
        """
        dialect = profile.dialect
        date_trunc_fn = self._get_date_trunc(dialect)

        for table in profile.fact_tables:
            date_cols = profile.time_columns.get(table, [])
            numeric_cols = profile.numeric_columns.get(table, [])

            if not date_cols or not numeric_cols:
                continue

            # Use the first date column and each numeric column
            date_col = date_cols[0]

            for num_col in numeric_cols[:3]:  # cap at 3 metrics per table
                metric_name = f"{table}_{num_col}".lower()
                # Build the extraction query
                trunc_expr = date_trunc_fn.format(col=date_col)
                query = (
                    f"SELECT {trunc_expr} AS ds, "
                    f"SUM({num_col}) AS y "
                    f"FROM {table} "
                    f"GROUP BY ds ORDER BY ds"
                )
                profile.time_series_metrics[metric_name] = query

        profile.has_time_series = len(profile.time_series_metrics) > 0

        if profile.has_time_series:
            logger.info(
                f"Discovered {len(profile.time_series_metrics)} time-series metrics: "
                f"{list(profile.time_series_metrics.keys())[:5]}..."
            )
        else:
            logger.info("No time-series metrics discovered in this schema")

    @staticmethod
    def _get_date_trunc(dialect: str) -> str:
        """Get the date_trunc expression template for the dialect.

        Returns a format string with {col} placeholder.
        """
        if dialect in ("duckdb", "postgresql"):
            return "date_trunc('month', {col})::DATE"
        elif dialect == "mysql":
            return "DATE_FORMAT({col}, '%Y-%m-01')"
        elif dialect == "sqlite":
            return "strftime('%Y-%m-01', {col})"
        else:
            return "date_trunc('month', {col})"

    # ── Step 9: Domain Description ───────────────────────────────────

    def _build_description(self, profile: DomainProfile):
        """Build human-readable domain description for LLM prompts."""
        parts = [
            f"{profile.dialect_display} database with {profile.table_count} tables"
        ]
        if profile.fact_tables:
            fact_list = ", ".join(profile.fact_tables[:5])
            if len(profile.fact_tables) > 5:
                fact_list += f" (+{len(profile.fact_tables) - 5} more)"
            parts.append(f"{len(profile.fact_tables)} fact/transaction tables ({fact_list})")
        if profile.dimension_tables:
            dim_list = ", ".join(profile.dimension_tables[:5])
            if len(profile.dimension_tables) > 5:
                dim_list += f" (+{len(profile.dimension_tables) - 5} more)"
            parts.append(f"{len(profile.dimension_tables)} dimension/lookup tables ({dim_list})")
        if profile.has_time_series:
            parts.append(
                f"{len(profile.time_series_metrics)} forecastable metrics available"
            )
        else:
            parts.append("no time-series data detected")

        profile.domain_description = ". ".join(parts) + "."

    # ── Utilities ────────────────────────────────────────────────────

    @staticmethod
    def _tokenize(name: str) -> list[str]:
        """Split a snake_case or camelCase name into keyword tokens."""
        # Split on underscores
        tokens = name.lower().split("_")
        # Also split camelCase
        expanded = []
        for token in tokens:
            parts = re.findall(r'[a-z]+', token)
            expanded.extend(parts)
        return [t for t in expanded if t]
