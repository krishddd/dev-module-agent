"""
Ollama LLM Wrapper
==================
Wraps Ollama's chat/generate API for SQL generation,
chart code generation, and streaming responses.
Uses qwen3:8b as the default model.
"""

import httpx
import json
import os
import logging
import re
from typing import Optional, Generator

logger = logging.getLogger(__name__)


class OllamaLLM:
    """Local LLM inference via Ollama."""

    def __init__(
        self,
        host: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 120.0,
    ):
        self.host = (host or os.getenv("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
        self.model = model or os.getenv("OLLAMA_LLM_MODEL", "llama3.2:latest")
        self.timeout = timeout
        logger.info(f"OllamaLLM initialized: host={self.host}, model={self.model}")

    @staticmethod
    def no_model_response(question: str, error: str) -> str:
        """Return a helpful message when no LLM model is available.

        Args:
            question: The original question from the user.
            error: The error message that occurred.

        Returns:
            A helpful fallback message.
        """
        return (
            f"LLM model is not available on this instance. "
            f"Error: {error}\n\n"
            f"To use the SQL agent, ensure Ollama is running with a model loaded, "
            f"or set OLLAMA_HOST to point to a remote Ollama instance.\n\n"
            f"Your question was: {question}"
        )

    def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.1,
        max_tokens: int = 2048,
        model: Optional[str] = None,
        think: bool = False,
        extra_options: Optional[dict] = None,
    ) -> str:
        """Generate a completion from a prompt.

        Args:
            prompt: The user prompt.
            system: Optional system prompt.
            temperature: Sampling temperature (low for SQL accuracy).
            max_tokens: Maximum tokens to generate.
            model: Optional model name; defaults to this instance's model.
            think: If True, allow qwen3 to emit <think> reasoning blocks.
                   If False (default), disable thinking at the API level
                   so the model doesn't burn num_predict on reasoning.
            extra_options: Additional Ollama options (e.g. repeat_penalty).

        Returns:
            The generated text response.
        """
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        use_model = (model or self.model).strip()

        try:
            with httpx.Client(timeout=self.timeout) as client:
                options = {
                    "temperature": temperature,
                    "num_predict": max_tokens,
                }
                if extra_options:
                    options.update(extra_options)
                request_body = {
                    "model": use_model,
                    "messages": messages,
                    "stream": False,
                    "think": think,
                    "options": options,
                }
                response = client.post(
                    f"{self.host}/api/chat",
                    json=request_body,
                )
                response.raise_for_status()
                data = response.json()
                content = data.get("message", {}).get("content", "")
                # Strip thinking tags if present (qwen3 uses <think> blocks)
                content = self._strip_thinking(content)
                return content.strip()

        except httpx.HTTPStatusError as e:
            logger.error(f"Ollama generate error: {e.response.status_code} - {e.response.text}")
            raise
        except httpx.ConnectError:
            raise ConnectionError(f"Ollama not reachable at {self.host}")

    def generate_stream(
        self,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.1,
        max_tokens: int = 2048,
        think: bool = False,
    ) -> Generator[str, None, None]:
        """Stream a completion token by token.

        Yields:
            Individual tokens/chunks of the response.
        """
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        try:
            with httpx.Client(timeout=self.timeout) as client:
                with client.stream(
                    "POST",
                    f"{self.host}/api/chat",
                    json={
                        "model": self.model,
                        "messages": messages,
                        "stream": True,
                        "think": think,
                        "options": {
                            "temperature": temperature,
                            "num_predict": max_tokens,
                        },
                    },
                ) as response:
                    response.raise_for_status()
                    in_thinking = False
                    for line in response.iter_lines():
                        if line:
                            try:
                                data = json.loads(line)
                                token = data.get("message", {}).get("content", "")
                                # Skip thinking blocks for streaming
                                if "<think>" in token:
                                    in_thinking = True
                                    continue
                                if "</think>" in token:
                                    in_thinking = False
                                    continue
                                if in_thinking:
                                    continue
                                if token:
                                    yield token
                            except json.JSONDecodeError:
                                continue

        except httpx.ConnectError:
            raise ConnectionError(f"Ollama not reachable at {self.host}")

    def generate_sql(
        self,
        question: str,
        schema_context: str,
        doc_context: str = "",
        sql_examples: str = "",
        schema_links: dict = None,
        dialect_display: str = "DuckDB",
    ) -> str:
        """Generate SQL using Chain-of-Thought prompting and optional schema links.

        Uses a Step 1→5 reasoning structure in the system prompt so qwen3:8b
        thinks through schema, joins, aggregations, and filters before writing SQL.

        Args:
            question:       Natural-language question.
            schema_context: Retrieved DDL / schema information from RAG.
            doc_context:    Retrieved business documentation.
            sql_examples:   Retrieved example question→SQL pairs.
            schema_links:   Optional dict from SchemaLinker with relevant_tables list.

        Returns:
            Generated SQL query string (markdown fences stripped).
        """
        schema_links_hint = ""
        if schema_links and schema_links.get("relevant_tables"):
            tables = schema_links["relevant_tables"]
            schema_links_hint = (
                f"\n=== SCHEMA-LINKED TABLES (focus on these) ===\n"
                f"{', '.join(tables)}\n"
            )

        dialect_hints = {
            "DuckDB": "DuckDB syntax: date_trunc(), strftime(), ILIKE, INTERVAL, CURRENT_DATE, PERCENTILE_CONT, LIST_AGG.",
            "PostgreSQL": "PostgreSQL syntax: date_trunc(), to_char(), ILIKE, INTERVAL, CURRENT_DATE, percentile_cont() WITHIN GROUP.",
            "MySQL": "MySQL syntax: DATE_FORMAT(), STR_TO_DATE(), LIKE, DATE_ADD/DATE_SUB, CURDATE(), GROUP_CONCAT.",
            "SQLite": "SQLite syntax: strftime(), date(), LIKE (case-insensitive by default), GROUP_CONCAT.",
        }
        dialect_hint = dialect_hints.get(dialect_display, dialect_hints["DuckDB"])

        system_prompt = (
            f"You are a grandmaster-level financial {dialect_display} SQL expert.\n\n"
            "/no_think\n\n"
            "APPROACH — Chain-of-Thought (execute steps internally):\n"
            "  Step 1 - UNDERSTAND: Parse the question; identify the metric "
            "(SUM/COUNT/AVG), dimension (GROUP BY column), filter (WHERE), "
            "and time range.\n"
            "  Step 2 - SCHEMA-LINK: From the provided schema, identify the exact "
            "tables and columns needed.  Prefer the schema-linked tables.\n"
            "  Step 3 - PLAN: Sketch SELECT … FROM … JOIN … WHERE … "
            "GROUP BY … ORDER BY … LIMIT …\n"
            f"  Step 4 - WRITE: Produce the precise {dialect_display} SQL.\n"
            "  Step 5 - VERIFY: Check — valid column names, proper join keys, "
            "correct aggregation, no missing GROUP BY columns.\n\n"
            "OUTPUT RULES:\n"
            "1. Output ONLY the SQL query — no explanations, no markdown, no code blocks.\n"
            "2. Use only tables and columns from the provided schema.\n"
            f"3. {dialect_hint}\n"
            "4. Use short aliases (t, a, i, b) for readability.\n"
            "5. Include proper aggregations for financial metrics.\n"
            "6. Add ORDER BY for ranked/top-N results.\n"
            "7. COALESCE(col, 0) where NULLs could skew aggregations.\n"
            "8. For growth: use LAG() window function or CTE self-join.\n"
            "9. For date periods: use date_trunc('month'/'quarter'/'year', col).\n"
            "10. NEVER use: DROP, DELETE, UPDATE, INSERT, ALTER, TRUNCATE, GRANT."
        )

        prompt = (
            f"=== DATABASE SCHEMA ===\n{schema_context}"
            f"{schema_links_hint}"
            f"\n=== BUSINESS GLOSSARY ===\n"
            f"{doc_context if doc_context else 'No additional business context.'}"
            f"\n\n=== EXAMPLE QUERIES (most similar to your question) ===\n"
            f"{sql_examples if sql_examples else 'No examples available.'}"
            f"\n\n=== QUESTION ===\n{question}"
            f"\n\nGenerate the SQL (apply Steps 1–5):"
        )

        raw = self.generate(prompt, system=system_prompt,
                            temperature=0.05, max_tokens=1024,
                            extra_options={"repeat_penalty": 1.3})
        return self._extract_sql(raw)

    def generate_chart_code(
        self,
        question: str,
        sql: str,
        columns: list[str],
        sample_data: str,
    ) -> str:
        """Generate Plotly chart code for query results.

        Args:
            question: Original question.
            sql: The SQL that was executed.
            columns: Column names from the result.
            sample_data: First few rows as string.

        Returns:
            Python code that creates a Plotly figure.
        """
        system_prompt = """You are a data visualization expert. Generate Python Plotly code.

RULES:
1. Output ONLY valid Python code — no explanations, no markdown.
2. The DataFrame is available as variable `df`.
3. Create the figure as variable `fig`.
4. Use plotly.express for simple charts, plotly.graph_objects for complex ones.
5. Add proper title, axis labels, and formatting.
6. Use a clean, professional color scheme.
7. Do NOT call fig.show() — the caller handles display.
8. Import plotly at the top of your code."""

        user_prompt = f"""Question: {question}
SQL: {sql}
Columns: {columns}
Sample data:
{sample_data}

Generate the Plotly chart code:"""

        raw = self.generate(user_prompt, system=system_prompt, temperature=0.2)
        return self._extract_code(raw)

    def self_correct_sql(
        self,
        question: str,
        bad_sql: str,
        error_message: str,
        schema_context: str,
        attempt: int = 1,
        dialect_display: str = "DuckDB",
    ) -> str:
        """Self-correct a failed SQL query using error feedback.

        Feeds the original question, broken SQL, DuckDB error message, and
        schema back to the model so it can reason about and fix the failure.

        Inspired by the SQL-SELF-CORRECTION and MAC-SQL approaches.

        Args:
            question:       Original natural-language question.
            bad_sql:        The SQL that caused an error.
            error_message:  The DuckDB exception message.
            schema_context: Relevant DDL to help the model fix column/table names.
            attempt:        Correction attempt number (shown in prompt for context).

        Returns:
            Corrected SQL string (markdown fences stripped).
        """
        system_prompt = (
            f"You are an expert {dialect_display} SQL debugger.\n\n"
            "/no_think\n\n"
            "Given a broken SQL query and its error message, produce a corrected version.\n\n"
            "RULES:\n"
            "1. Output ONLY the corrected SQL — no explanation, no markdown.\n"
            "2. Carefully read the error: wrong column names, wrong table names, "
            "type mismatches, and missing GROUP BY are the most common causes.\n"
            "3. Use only tables and columns that exist in the provided schema.\n"
            "4. Preserve the original analytical intent of the question.\n"
            "5. NEVER use: DROP, DELETE, UPDATE, INSERT, ALTER, TRUNCATE.\n"
            "6. If the error says 'truncated' or 'unclosed', the SQL was too long. "
            "Write a MUCH SIMPLER query: use fewer columns (max 5), avoid repeated "
            "CASE/COALESCE patterns, and split complex analysis into simpler parts."
        )

        prompt = (
            f"=== ORIGINAL QUESTION ===\n{question}\n\n"
            f"=== BROKEN SQL (attempt {attempt}) ===\n{bad_sql}\n\n"
            f"=== ERROR MESSAGE ===\n{error_message}\n\n"
            f"=== DATABASE SCHEMA ===\n{schema_context}\n\n"
            "Fix the SQL:"
        )

        raw = self.generate(prompt, system=system_prompt,
                            temperature=0.1, max_tokens=1024,
                            extra_options={"repeat_penalty": 1.3})
        return self._extract_sql(raw)

    def _strip_thinking(self, text: str) -> str:
        """Remove <think>...</think> blocks from qwen3 output."""
        return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()

    def _extract_sql(self, raw: str) -> str:
        """Extract SQL from LLM output, stripping markdown fences and degenerate loops."""
        # Remove markdown code blocks
        sql = re.sub(r"```(?:sql)?\s*", "", raw)
        sql = re.sub(r"```\s*$", "", sql)
        # Remove leading/trailing whitespace
        sql = sql.strip()
        # Remove trailing semicolons (DuckDB doesn't need them in API)
        sql = sql.rstrip(";").strip()

        # ── Detect and fix SQL generation loops ──────────────────────
        # qwen3:8b sometimes gets stuck repeating the same SELECT column
        # expression 30+ times (e.g., the same COALESCE line over and over).
        # Detect lines that appear more than 3 times and keep only the first 3.
        lines = sql.split('\n')
        if len(lines) > 15:
            seen_counts: dict[str, int] = {}
            deduped: list[str] = []
            for line in lines:
                normalized = line.strip()
                if not normalized:
                    deduped.append(line)
                    continue
                count = seen_counts.get(normalized, 0)
                seen_counts[normalized] = count + 1
                if count < 3:  # keep up to 3 occurrences (generous for real SQL)
                    deduped.append(line)
                # else: skip repeated line

            if len(deduped) < len(lines):
                removed = len(lines) - len(deduped)
                logger.warning(
                    f"SQL loop detected: removed {removed} duplicate lines "
                    f"({len(lines)} → {len(deduped)})"
                )
                sql = '\n'.join(deduped)

        # ── Fix missing/split JOIN keywords ──────────────────────────
        # qwen3:8b has two common JOIN mistakes:
        #
        # Pattern A (missing JOIN):
        #   FROM t1
        #       t2 alias ON ...          ← missing JOIN keyword
        #
        # Pattern B (split JOIN — table on next line):
        #   LEFT JOIN
        #       t2 alias ON ...          ← LEFT JOIN on prev line, table below
        #
        # Fix both by scanning line-by-line.
        _JOIN_KEYWORDS = {"JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "FULL"}
        _SQL_KEYWORDS = {
            "SELECT", "FROM", "WHERE", "GROUP", "ORDER", "HAVING",
            "LIMIT", "UNION", "WITH", "ON", "AND", "OR", "SET",
            "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "FULL", "JOIN",
        }
        fixed_lines = sql.split('\n')
        for i in range(1, len(fixed_lines)):
            stripped = fixed_lines[i].strip()
            # Check if this line looks like "table_name alias ON ..."
            # (starts with a non-keyword word, followed by another word, then ON)
            parts = stripped.split()
            if len(parts) >= 3 and parts[0].upper() not in _SQL_KEYWORDS and parts[2].upper() == "ON":
                # Check previous non-empty line
                prev_stripped = ""
                for j in range(i - 1, -1, -1):
                    prev_stripped = fixed_lines[j].strip()
                    if prev_stripped:
                        break
                prev_last_word = prev_stripped.split()[-1].upper() if prev_stripped.split() else ""
                leading_ws = fixed_lines[i][:len(fixed_lines[i]) - len(fixed_lines[i].lstrip())]

                if prev_last_word in _JOIN_KEYWORDS:
                    # Pattern B: "LEFT JOIN\n    table alias ON" → merge lines
                    fixed_lines[i] = f"{leading_ws}{stripped}"
                    # Append to previous line instead
                    fixed_lines[j] = f"{fixed_lines[j].rstrip()} {stripped}"
                    fixed_lines[i] = ""  # blank this line
                else:
                    # Pattern A: missing JOIN → prepend "JOIN"
                    fixed_lines[i] = f"{leading_ws}JOIN {stripped}"

        sql = '\n'.join(line for line in fixed_lines if line.strip() or not fixed_lines)
        # Clean up any blank lines this may have created
        sql = re.sub(r'\n\s*\n', '\n', sql)

        return sql

    def _extract_code(self, raw: str) -> str:
        """Extract Python code from LLM output."""
        # Try to find code between ``` markers
        match = re.search(r"```(?:python)?\s*(.*?)```", raw, re.DOTALL)
        if match:
            return match.group(1).strip()
        return raw.strip()

    def health_check(self) -> dict:
        """Check if Ollama LLM service is healthy."""
        try:
            with httpx.Client(timeout=5.0) as client:
                r = client.get(f"{self.host}/api/tags")
                r.raise_for_status()
                models = [m["name"] for m in r.json().get("models", [])]
                has_model = any(self.model in m for m in models)
                return {
                    "status": "healthy" if has_model else "model_missing",
                    "host": self.host,
                    "model": self.model,
                    "available_models": models,
                    "model_loaded": has_model,
                }
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}
