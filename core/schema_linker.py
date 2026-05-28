"""
Schema Linker — MDL-Inspired Table & Column Pruning
====================================================
Identifies which tables/columns are relevant to a question
before SQL generation, reducing prompt noise and improving accuracy.

Inspired by CHESS (2024) contextual schema linking approach.
"""
import re, logging
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from domain_profile import DomainProfile

logger = logging.getLogger(__name__)


@dataclass
class SchemaLinks:
    """Result of schema linking — pruned context for SQL generation."""
    relevant_tables: list[str] = field(default_factory=list)
    relevant_columns: dict[str, list[str]] = field(default_factory=dict)
    pruned_ddl: str = ""
    confidence: float = 0.0

    def to_dict(self) -> dict:
        return {
            "relevant_tables": self.relevant_tables,
            "relevant_columns": self.relevant_columns,
            "confidence": round(self.confidence, 3),
        }


# Financial domain keyword → table affinity map
# Boosts score for tables when domain keywords appear in the question
_DOMAIN_AFFINITIES: dict[str, list[str]] = {
    "transaction": [
        "transaction", "payment", "transfer", "debit", "credit",
        "spend", "spent", "paid", "charge", "amount", "fee",
        "deposit", "withdrawal", "purchase",
    ],
    "account": [
        "account", "wallet", "balance", "fund", "portfolio",
        "holder", "opening", "closing",
    ],
    "invoice": [
        "invoice", "bill", "receipt", "order", "due", "overdue",
        "payable", "receivable", "outstanding", "vendor", "client",
    ],
    "budget": [
        "budget", "target", "plan", "allocation", "forecast",
        "variance", "actual vs", "overspend", "underspend",
    ],
    "exchange": [
        "exchange", "currency", "forex", "rate", "convert",
        "usd", "eur", "gbp", "inr", "fx", "cross-rate",
    ],
    "financial_overview": [
        "financial", "risk", "flag", "health", "overview",
        "performance", "analysis", "summary", "dashboard",
        "kpi", "metric", "ratio", "liquidity", "solvency",
        "cash flow", "working capital", "runway",
    ],
}

# Dimension keywords → lookup table that MUST be included when the keyword
# appears in the question. Prevents JOIN target tables from being pruned
# out of schema links (e.g. "for each department" needs the departments table).
_DIMENSION_HINTS: dict[str, str] = {
    "department":  "departments",
    "customer":    "customers",
    "vendor":      "vendors",
    "supplier":    "vendors",
    "employee":    "employees",
    "staff":       "employees",
    "company":     "companies",
    "product":     "products",
    "project":     "projects",
    "cost center": "cost_centers",
    "cost_center": "cost_centers",
    "bank":        "bank_accounts",
}

# Aggregation / time keywords that suggest any financial table
_UNIVERSAL_KEYWORDS = [
    "total", "sum", "average", "avg", "count", "revenue",
    "profit", "loss", "income", "expense", "cost", "growth",
    "trend", "monthly", "weekly", "daily", "quarterly", "yearly",
    "top", "bottom", "highest", "lowest", "max", "min",
]


class SchemaLinker:
    """
    MDL-inspired schema linker with dynamic discovery support.

    Scores every table by relevance to the incoming question using:
      - Direct table-name word overlap          (+3.0 per match)
      - Column-name word overlap                (+1.0 per match)
      - Financial domain keyword affinity       (+2.0 per domain hit)
      - Universal aggregation keywords present  (+0.5 bonus to all tables)

    Returns a pruned DDL string containing only the top-k most relevant
    tables, significantly reducing LLM context tokens.

    Supports optional DomainProfile for dynamic configuration:
      - dimension_hints: lookup table keywords
      - fk_parent_map: FK column → parent table mappings
      - core_tables: fallback tables for low-confidence queries
      - domain_keywords: domain-specific keyword affinity boosts
    """

    def __init__(self, db, llm=None, domain_profile: Optional["DomainProfile"] = None):
        """
        Args:
            db:             DatabaseConnector instance (must have get_tables, get_table_ddl, get_columns).
            llm:            Optional OllamaLLM for fallback disambiguation (not used in v1).
            domain_profile: Optional DomainProfile with dynamic configuration.
        """
        self.db = db
        self.llm = llm
        self.domain_profile = domain_profile
        self._schema_cache: Optional[dict] = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_full_schema(self) -> dict:
        """
        Build and cache {table_name: {columns: [...], col_types: {...}, ddl: str}}.
        Only fetched once per SchemaLinker lifetime (invalidated by invalidate_cache).

        BUG FIX: Use db.get_columns() instead of db.conn.execute(PRAGMA...).
        DatabaseConnector has no .conn attribute — the internal DuckDB connection
        is _duckdb_conn. Always use the public API methods instead.
        """
        if self._schema_cache is not None:
            return self._schema_cache

        tables = self.db.get_tables()
        schema: dict = {}
        for t in tables:
            try:
                # FIX: Use db.get_columns(t) — returns list[dict] with keys:
                # name, type, nullable, primary_key  (see DatabaseConnector.get_columns)
                col_dicts = self.db.get_columns(t)

                if not col_dicts:
                    column_names = []
                    col_types = {}
                elif isinstance(col_dicts[0], dict):
                    # Correct path: list[dict] from DatabaseConnector.get_columns()
                    column_names = [c["name"] for c in col_dicts]
                    col_types = {c["name"]: c.get("type", "") for c in col_dicts}
                elif isinstance(col_dicts[0], tuple):
                    # Legacy path: list of (name, type) tuples
                    column_names = [c[0] for c in col_dicts]
                    col_types = dict(col_dicts)
                else:
                    # Last resort: plain list of name strings
                    column_names = [str(c) for c in col_dicts]
                    col_types = {}

                schema[t] = {
                    "columns": column_names,
                    "col_types": col_types,
                    "ddl": self.db.get_table_ddl(t),
                }
            except Exception as exc:
                logger.warning(f"SchemaLinker: could not load schema for '{t}': {exc}")
        self._schema_cache = schema
        logger.debug(f"SchemaLinker: cached schema for {len(schema)} tables")
        return schema

    def _score_table(
        self,
        table_name: str,
        columns: list[str],
        question_tokens: set[str],
        question_lower: str,
        has_universal: bool,
    ) -> float:
        """Return a relevance score for one table against the question."""
        score = 0.0

        # 1. Table-name word match
        table_words = set(re.split(r"[_\s]", table_name.lower()))
        for tw in table_words:
            if len(tw) > 2 and tw in question_tokens:
                score += 3.0

        # 2. Column-name word match
        for col in columns:
            col_words = set(re.split(r"[_\s]", col.lower()))
            for cw in col_words:
                if len(cw) > 2 and cw in question_tokens:
                    score += 1.0

        # 3. Domain affinity (static + dynamic from profile)
        affinities = self._get_domain_affinities()
        for tbl_key, keywords in affinities.items():
            if tbl_key in table_name.lower():
                for kw in keywords:
                    if kw in question_lower:
                        score += 2.0

        # 4. Universal keyword bonus (small boost so aggregation queries pick all tables)
        if has_universal:
            score += 0.5

        return score

    @staticmethod
    def _table_name_mentioned_in_question(table_name: str, question_lower: str) -> bool:
        """True if the user literally names this table (underscore or space form)."""
        t = table_name.lower()
        if t in question_lower:
            return True
        spaced = t.replace("_", " ")
        if len(spaced) >= 5 and spaced in question_lower:
            return True
        return False

    def _get_domain_affinities(self) -> dict[str, list[str]]:
        """
        Get domain affinity keywords. Merges static defaults with dynamic
        keywords from domain_profile if available.
        """
        affinities = dict(_DOMAIN_AFFINITIES)
        if self.domain_profile and hasattr(self.domain_profile, "domain_keywords"):
            # Merge profile keywords into affinities
            for domain, keywords in self.domain_profile.domain_keywords.items():
                if domain in affinities:
                    # Append unique keywords to existing domain
                    affinities[domain] = list(
                        set(affinities[domain]) | set(keywords)
                    )
                else:
                    # Add new domain from profile
                    affinities[domain] = keywords
        return affinities

    def _get_dimension_hints(self) -> dict[str, str]:
        """
        Get dimension keyword → table mappings.

        IMPORTANT: Always MERGE static hints with profile hints — never replace.
        The profile may classify very few tables as dimensions (e.g. only 1 when
        the DB has mostly fact tables), which would lose important static hints
        like "department"→departments, "customer"→customers, "vendor"→vendors.
        Profile hints take precedence on conflicts, but static hints fill gaps.
        Both are then filtered to only include tables that actually exist in the DB.
        """
        hints = dict(_DIMENSION_HINTS)  # start with static fallback
        if self.domain_profile and hasattr(self.domain_profile, "dimension_hints"):
            # Profile hints win on key conflicts
            hints.update(self.domain_profile.dimension_hints)
        return hints

    def _get_fk_parent_map(self) -> dict[str, tuple]:
        """
        Get FK column → parent table mappings. Prefers domain_profile.fk_parent_map
        if available, falls back to static _FK_TO_PARENT.
        """
        if self.domain_profile and hasattr(self.domain_profile, "fk_parent_map"):
            return self.domain_profile.fk_parent_map
        # Construct static map from module-level constant
        return {
            "company_id":    ("companies",    None),
            "department_id": ("departments",  "department"),
            "customer_id":   ("customers",    "customer"),
            "vendor_id":     ("vendors",      "vendor"),
            "employee_id":   ("employees",    "employee"),
            "product_id":    ("products",     "product"),
            "project_id":    ("projects",     "project"),
            "period_id":     ("fiscal_periods", "period"),
        }

    def _get_core_tables(self) -> list[str]:
        """
        Get core fallback tables for low-confidence queries. Prefers
        domain_profile.core_tables if available, falls back to static defaults.
        """
        if self.domain_profile and hasattr(self.domain_profile, "core_tables"):
            return self.domain_profile.core_tables
        return [
            "general_ledger", "accounts_receivable", "accounts_payable",
            "bank_accounts", "sales_orders", "expense_claims",
        ]

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def link(self, question: str, top_k: int = 5) -> SchemaLinks:
        """
        Identify the most relevant tables for *question* and return a
        pruned SchemaLinks object ready to be injected into the SQL prompt.

        Args:
            question: Natural-language question from the user.
            top_k:    Maximum number of tables to return (default 5).

        Returns:
            SchemaLinks with relevant_tables, relevant_columns, pruned_ddl, confidence.
        """
        schema = self._get_full_schema()
        if not schema:
            return SchemaLinks()

        question_lower = question.lower()
        question_tokens = set(re.findall(r"\b[a-z]{3,}\b", question_lower))
        has_universal = any(kw in question_lower for kw in _UNIVERSAL_KEYWORDS)

        # Tables whose physical name is spelled out in the question (must be included)
        explicit_tables = {
            t for t in schema if self._table_name_mentioned_in_question(t, question_lower)
        }

        # Score every table
        scores: dict[str, float] = {}
        for table, info in schema.items():
            scores[table] = self._score_table(
                table, info["columns"], question_tokens, question_lower, has_universal
            )

        if len(explicit_tables) > top_k:
            explicit_tables = set(
                sorted(explicit_tables, key=lambda t: scores.get(t, 0.0), reverse=True)[
                    :top_k
                ]
            )

        sorted_tables = sorted(scores.items(), key=lambda x: x[1], reverse=True)

        # Select relevant tables
        if all(s == 0.0 for _, s in sorted_tables):
            # Fallback: include all (or up to top_k), but honour explicit table names
            if explicit_tables:
                rest = [t for t, _ in sorted_tables if t not in explicit_tables]
                explicit_ordered = sorted(
                    explicit_tables, key=lambda t: scores.get(t, 0.0), reverse=True
                )
                relevant_tables = explicit_ordered + rest[
                    : max(0, top_k - len(explicit_tables))
                ]
            else:
                relevant_tables = [t for t, _ in sorted_tables[:top_k]]
            confidence = 0.1
        else:
            # Include tables with score > 0, capped at top_k
            scored_positive = [t for t, s in sorted_tables if s > 0.0]
            if explicit_tables:
                # Always retain explicitly named tables, then fill remaining slots by score
                rest = [t for t in scored_positive if t not in explicit_tables]
                explicit_ordered = sorted(
                    explicit_tables, key=lambda t: scores.get(t, 0.0), reverse=True
                )
                relevant_tables = explicit_ordered + rest[
                    : max(0, top_k - len(explicit_tables))
                ]
            else:
                relevant_tables = scored_positive[:top_k]
            if not relevant_tables:
                relevant_tables = [sorted_tables[0][0]]

            # ── Force-include dimension/lookup tables referenced in the question ──
            dimension_hints = self._get_dimension_hints()
            for keyword, dim_table in dimension_hints.items():
                if keyword in question_lower and dim_table in schema and dim_table not in relevant_tables:
                    relevant_tables.append(dim_table)
                    logger.info(
                        f"SchemaLinker: force-included '{dim_table}' "
                        f"(dimension keyword '{keyword}' in question)"
                    )

            total_score = sum(scores[t] for t in relevant_tables) + 15.0 * len(
                explicit_tables
            )
            # Normalise confidence: saturates at ~20 points
            confidence = min(total_score / 20.0, 1.0)

        # ── Low-confidence broadening ────────────────────────────────────
        # When the question is too vague for precise linking (e.g.
        # "financial risk flags"), include core financial tables so the LLM
        # has enough schema context to generate meaningful SQL.
        # Cap at 5 total tables to avoid overwhelming qwen3:8b's context.
        core_tables = self._get_core_tables()
        _MAX_BROADENED = 5
        if confidence < 0.15 and len(relevant_tables) < _MAX_BROADENED:
            for core_table in core_tables:
                if len(relevant_tables) >= _MAX_BROADENED:
                    break
                if core_table in schema and core_table not in relevant_tables:
                    relevant_tables.append(core_table)
            logger.info(
                f"SchemaLinker: low confidence ({confidence:.2f}), "
                f"broadened to include core tables → {relevant_tables}"
            )
        # ── FK-aware parent table auto-inclusion ─────────────────────────
        # When selected tables have FK columns like `company_id`, the LLM
        # frequently generates JOINs to the parent table. Auto-include
        # the most important parents to prevent "table not found" errors.
        # Cap total at 7 to avoid context overload on qwen3:8b.
        fk_parent_map = self._get_fk_parent_map()
        _MAX_TOTAL_TABLES = 7
        fk_parents_added = []
        for t in list(relevant_tables):  # iterate a copy
            if len(relevant_tables) >= _MAX_TOTAL_TABLES:
                break
            for col in schema.get(t, {}).get("columns", []):
                if len(relevant_tables) >= _MAX_TOTAL_TABLES:
                    break
                col_lower = col.lower()
                if col_lower in fk_parent_map:
                    parent, keyword = fk_parent_map[col_lower]
                    if parent in schema and parent not in relevant_tables:
                        # Only add if: no keyword required, or keyword in question
                        if keyword is None or keyword in question_lower:
                            relevant_tables.append(parent)
                            fk_parents_added.append(f"{parent} (via {t}.{col})")
        if fk_parents_added:
            logger.info(
                f"SchemaLinker: auto-included parent tables: {fk_parents_added}"
            )

        # Build pruned DDL and column map
        ddl_parts: list[str] = []
        relevant_columns: dict[str, list[str]] = {}
        for t in relevant_tables:
            if t in schema:
                ddl_parts.append(schema[t]["ddl"])
                relevant_columns[t] = schema[t]["columns"]

        logger.info(
            f"SchemaLinker: '{question[:50]}' → tables={relevant_tables} "
            f"(conf={confidence:.2f})"
        )

        return SchemaLinks(
            relevant_tables=relevant_tables,
            relevant_columns=relevant_columns,
            pruned_ddl="\n\n".join(ddl_parts),
            confidence=confidence,
        )

    def invalidate_cache(self):
        """Force re-fetch of schema on next call (use after DDL changes)."""
        self._schema_cache = None
        logger.info("SchemaLinker: schema cache invalidated")
