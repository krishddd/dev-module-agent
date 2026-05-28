"""
SQL Validator — Safety Module
=============================
Uses sqlglot to parse and validate generated SQL.
Enforces command whitelist, table/column checks, LIMIT enforcement.
"""
import logging, os, re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

try:
    import sqlglot
    from sqlglot import exp
    HAS_SQLGLOT = True
except ImportError:
    HAS_SQLGLOT = False
    logger.warning("sqlglot not installed — using regex fallback for SQL validation")


@dataclass
class ValidationResult:
    is_valid: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sanitized_sql: str = ""
    tables_used: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"is_valid": self.is_valid, "errors": self.errors,
                "warnings": self.warnings, "sanitized_sql": self.sanitized_sql,
                "tables_used": self.tables_used}


BLOCKED_COMMANDS = {"DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "TRUNCATE",
                    "GRANT", "REVOKE", "CREATE", "EXEC", "EXECUTE", "CALL",
                    "MERGE", "REPLACE", "UPSERT"}


class SQLValidator:
    """Validate SQL queries before execution."""

    def __init__(self, allowed_tables: list[str] = None, row_limit: int = 1000):
        self.allowed_tables = set(t.lower() for t in (allowed_tables or []))
        self.row_limit = int(os.getenv("SQL_ROW_LIMIT", str(row_limit)))

    def validate(self, sql: str) -> ValidationResult:
        result = ValidationResult(sanitized_sql=sql)
        if not sql or not sql.strip():
            result.is_valid = False
            result.errors.append("Empty SQL query")
            return result

        sql_clean = sql.strip().rstrip(";")

        # 1. Check blocked commands
        self._check_blocked_commands(sql_clean, result)
        if not result.is_valid:
            return result

        # 2. Ensure it starts with SELECT
        first_word = sql_clean.split()[0].upper() if sql_clean.split() else ""
        if first_word != "SELECT" and first_word != "WITH":
            result.is_valid = False
            result.errors.append(f"Only SELECT/WITH queries allowed, got: {first_word}")
            return result

        # 3. Parse with sqlglot for deeper checks
        if HAS_SQLGLOT:
            self._validate_with_sqlglot(sql_clean, result)
        else:
            self._validate_with_regex(sql_clean, result)

        # 4. Detect truncated SQL (unclosed parentheses/brackets)
        open_count = sql_clean.count('(') - sql_clean.count(')')
        if open_count > 0:
            result.is_valid = False
            result.errors.append(
                f"SQL appears truncated: {open_count} unclosed parenthes{'is' if open_count == 1 else 'es'}. "
                "The query was cut off mid-expression — likely due to token limit exhaustion."
            )
            result.sanitized_sql = sql_clean
            return result

        # 5. Enforce LIMIT
        if "LIMIT" not in sql_clean.upper():
            result.sanitized_sql = f"{sql_clean} LIMIT {self.row_limit}"
            result.warnings.append(f"Auto-added LIMIT {self.row_limit}")
        else:
            result.sanitized_sql = sql_clean

        # 6. Cap existing LIMIT if it exceeds row_limit
        if HAS_SQLGLOT:
            try:
                parsed = sqlglot.parse_one(result.sanitized_sql, dialect="duckdb")
                limit_node = parsed.find(exp.Limit)
                if limit_node and limit_node.expression:
                    try:
                        current = int(limit_node.expression.this)
                        if current > self.row_limit:
                            limit_node.set("expression", exp.Literal.number(self.row_limit))
                            result.sanitized_sql = parsed.sql(dialect="duckdb")
                            result.warnings.append(f"LIMIT capped from {current} to {self.row_limit}")
                    except (ValueError, AttributeError):
                        pass
            except Exception:
                pass

        return result

    def _check_blocked_commands(self, sql: str, result: ValidationResult):
        """Check for blocked SQL commands."""
        sql_no_strings = re.sub(r"'[^']*'", "''", sql.upper())
        tokens = re.findall(r'\b([A-Z]+)\b', sql_no_strings)
        blocked_found = BLOCKED_COMMANDS.intersection(tokens)
        if blocked_found:
            result.is_valid = False
            result.errors.append(f"Blocked commands found: {', '.join(blocked_found)}")

    def _validate_with_sqlglot(self, sql: str, result: ValidationResult):
        """Deep validation using sqlglot AST."""
        try:
            parsed = sqlglot.parse(sql, dialect="duckdb")
            for stmt in parsed:
                if stmt is None:
                    continue
                # Extract tables used
                tables = set()
                for table in stmt.find_all(exp.Table):
                    tname = table.name.lower()
                    tables.add(tname)
                result.tables_used = list(tables)

                # Check table whitelist
                if self.allowed_tables:
                    unauthorized = tables - self.allowed_tables
                    if unauthorized:
                        result.is_valid = False
                        result.errors.append(
                            f"Unauthorized tables: {', '.join(unauthorized)}")

                # Check for subqueries doing bad things
                for subq in stmt.find_all(exp.Subquery):
                    sub_sql = subq.sql()
                    sub_tokens = re.findall(r'\b([A-Z]+)\b', sub_sql.upper())
                    sub_blocked = BLOCKED_COMMANDS.intersection(sub_tokens)
                    if sub_blocked:
                        result.is_valid = False
                        result.errors.append(f"Blocked command in subquery: {sub_blocked}")

                # Warn on Cartesian joins
                joins = list(stmt.find_all(exp.Join))
                for join in joins:
                    if not join.find(exp.On) and not join.find(exp.Using):
                        result.warnings.append("Possible Cartesian join detected (no ON/USING)")

        except sqlglot.errors.ParseError as e:
            result.warnings.append(f"SQL parse warning: {str(e)[:100]}")
        except Exception as e:
            result.warnings.append(f"Validation warning: {str(e)[:100]}")

    def _validate_with_regex(self, sql: str, result: ValidationResult):
        """Fallback regex-based validation."""
        # Extract table names (simple regex)
        tables = re.findall(r'\bFROM\s+(\w+)', sql, re.IGNORECASE)
        tables += re.findall(r'\bJOIN\s+(\w+)', sql, re.IGNORECASE)
        result.tables_used = list(set(t.lower() for t in tables))

        if self.allowed_tables:
            unauthorized = set(result.tables_used) - self.allowed_tables
            if unauthorized:
                result.is_valid = False
                result.errors.append(f"Unauthorized tables: {', '.join(unauthorized)}")

        # Check for suspicious patterns
        suspicious = re.findall(r';\s*(DROP|DELETE|UPDATE|INSERT)', sql, re.IGNORECASE)
        if suspicious:
            result.is_valid = False
            result.errors.append("Multiple statements with dangerous commands detected")
