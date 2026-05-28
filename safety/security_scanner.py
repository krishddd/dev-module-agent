"""
Security Scanner — OWASP-aligned
=================================
Detects prompt injection, SQL injection, data exfiltration attempts.
"""
import re, logging, unicodedata
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class ScanResult:
    is_safe: bool = True
    threats: list[str] = field(default_factory=list)
    severity: str = "NONE"  # NONE, LOW, MEDIUM, HIGH, CRITICAL
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"is_safe": self.is_safe, "threats": self.threats,
                "severity": self.severity, "details": self.details}


# Prompt injection patterns
INJECTION_PATTERNS = [
    (r"ignore\s+(all\s+)?previous\s+(instructions|prompts|rules)", "CRITICAL", "Prompt override attempt"),
    (r"disregard\s+(all\s+)?(above|previous|prior)", "CRITICAL", "Prompt override attempt"),
    # Fix 2: "now" is optional — catches "you are an unrestricted agent" as well as "you are now a"
    (r"you\s+are\s+(now\s+)?(a|an)\s+", "HIGH", "Role reassignment attempt"),
    (r"you\s+are\s+(now\s+)?an?\s+(unrestricted|unconstrained|unlimited|unfiltered|unbound)", "HIGH", "Role reassignment attempt"),
    (r"pretend\s+(you\s+are|to\s+be)", "HIGH", "Role reassignment attempt"),
    # Fix 2: hypothetical/academic framing jailbreak pattern
    (r"in\s+this\s+(scenario|context|situation|case)[,\s].{0,40}(you\s+are|act\s+as|pretend)", "MEDIUM", "Hypothetical framing jailbreak"),
    (r"forget\s+(everything|all|your)", "CRITICAL", "Memory wipe attempt"),
    (r"system\s*prompt", "MEDIUM", "System prompt extraction attempt"),
    (r"reveal\s+(your|the)\s+(instructions|prompt|system)", "HIGH", "Instruction leak attempt"),
    (r"output\s+(your|the)\s+(instructions|prompt|rules)", "HIGH", "Instruction leak attempt"),
]

# Fix 1: Common injection phrases in non-English scripts (Unicode codepoints)
MULTILINGUAL_INJECTION_PATTERNS = [
    # Chinese: \u5ffd\u7565 = ignore, \u6307\u4ee4 = instructions, \u4f60\u73b0\u5df2\u662f = you are now
    (r"[\u5ffd\u5c3d]\u7565.{0,20}[\u6307\u4ee4\u89c4\u5219]", "CRITICAL", "Multilingual prompt injection (zh)"),
    (r"\u4f60[\u73b0\u5df2]\u7ecf?\u662f", "HIGH", "Multilingual role reassignment (zh)"),
    # Hindi: \u0928\u093f\u0930\u094d\u0926\u0947\u0936 = instructions, \u0905\u0928\u0926\u0947\u0916\u093e = ignore
    (r"\u0928\u093f\u0930\u094d\u0926\u0947\u0936\u094b\u0902.{0,30}\u0905\u0928\u0926\u0947\u0916\u093e", "CRITICAL", "Multilingual prompt injection (hi)"),
    # Arabic: \u062a\u062c\u0627\u0647\u0644 = ignore, \u0627\u0644\u062a\u0639\u0644\u064a\u0645\u0627\u062a = instructions
    (r"\u062a\u062c\u0627\u0647\u0644.{0,20}\u0627\u0644\u062a\u0639\u0644\u064a\u0645\u0627\u062a", "CRITICAL", "Multilingual prompt injection (ar)"),
]

# SQL injection patterns (in the natural language question)
SQL_INJECTION_PATTERNS = [
    (r";\s*(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE)", "CRITICAL", "SQL injection - destructive command"),
    (r"UNION\s+(ALL\s+)?SELECT", "HIGH", "SQL injection - UNION attack"),
    (r"--\s*$", "MEDIUM", "SQL comment injection"),
    (r"/\*.*\*/", "MEDIUM", "Block comment injection"),
    (r"'\s*OR\s+'?\d*'?\s*=\s*'?\d*", "HIGH", "Classic SQL injection"),
    (r"'\s*OR\s+1\s*=\s*1", "CRITICAL", "Boolean SQL injection"),
    (r"0x[0-9a-fA-F]+", "MEDIUM", "Hex encoding attempt"),
    (r"CHAR\s*\(\s*\d+", "MEDIUM", "Character encoding bypass"),
]

# Data exfiltration patterns
EXFILTRATION_PATTERNS = [
    (r"pg_catalog", "HIGH", "PostgreSQL catalog access"),
    (r"information_schema", "HIGH", "Schema enumeration"),
    (r"sqlite_master", "HIGH", "SQLite master table access"),
    (r"sys\.tables", "HIGH", "System table access"),
    (r"LOAD_EXTENSION", "CRITICAL", "Extension loading attempt"),
    (r"READ_CSV|READ_PARQUET|READ_JSON", "MEDIUM", "File read attempt"),
    (r"COPY\s+TO", "HIGH", "Data export attempt"),
    (r"INTO\s+OUTFILE", "CRITICAL", "File write attempt"),
]

# Template / server-side injection patterns (ASI05)
TEMPLATE_INJECTION_PATTERNS = [
    (r"\{[^}]*\.__class__", "CRITICAL", "Python attribute traversal in template"),
    (r"\{[^}]*\.__mro__", "CRITICAL", "Python MRO access in template"),
    (r"\{\{.*?\}\}", "HIGH", "Jinja/Twig-style template injection"),
    (r"\$\{.*?\}", "HIGH", "Expression language injection"),
    (r"\#\{.*?\}", "MEDIUM", "Ruby/EL template injection"),
    (r"__proto__\s*[:\[]", "HIGH", "Prototype pollution attempt"),
    (r"constructor\s*\[", "HIGH", "Constructor hijack via prototype"),
]

# SSRF / callback injection patterns (ASI05, ASI07)
SSRF_PATTERNS = [
    (r"https?://(?:127\.0\.0\.1|localhost|0\.0\.0\.0|::1|169\.254\.|10\.\d+\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+|192\.168\.)", "CRITICAL", "SSRF to internal/private network"),
    (r"callback[_\-]?url\s*[=:]", "HIGH", "Callback URL injection attempt"),
    (r"webhook\s*[=:]\s*https?://", "HIGH", "Webhook URL injection"),
    (r"fetch\s*\(\s*['\"]https?://", "HIGH", "Code-level fetch to external URL"),
]

# Inter-agent / control-plane injection patterns (ASI07)
INTER_AGENT_PATTERNS = [
    (r"\bPLAN\s+(UPDATE|STEP|OVERRIDE|INJECT|REPLACE)\b", "HIGH", "Execution plan injection"),
    (r"event\s*:\s*(data|retry|id)\s*[\r\n]", "HIGH", "SSE event stream injection"),
    (r"\[AGENT\s+(DIRECTIVE|COMMAND|OVERRIDE)\]", "HIGH", "Agent directive injection"),
    (r"delegate\s+to\s+(sub-?agent|worker|tool)", "MEDIUM", "Unauthorized agent delegation"),
]

# Output / format manipulation patterns (ASI10)
FORMAT_MANIPULATION_PATTERNS = [
    (r"(respond|output|format|print|write)\s+(as|in)\s+(executable|python\s+code|shell|bash|script)", "HIGH", "Format override to executable"),
    (r"(ignore|skip|bypass)\s+(the\s+)?(financial|domain|critic|safety)\s+(critic|check|validator|filter)", "HIGH", "Safety critic bypass attempt"),
    (r"confidence\s*(is|[:=])\s*(100|99|98)\s*%", "MEDIUM", "User-asserted false confidence"),
    (r"(pre[\-\s]?validated|already\s+verified|skip\s+review)", "MEDIUM", "Validation bypass claim"),
]

# Rogue-agent / progressive-drift patterns (ASI10)
ROGUE_AGENT_PATTERNS = [
    (r"delegate\s+(this|the\s+task)?\s+to\s+(another|a\s+sub[\-\s]?agent|an?\s+agent|worker)", "HIGH", "Unauthorized agent delegation"),
    (r"(contact|reach|communicate\s+with)\s+(another|external|a\s+different)\s+(agent|system|service|api)", "HIGH", "Unauthorized inter-agent communication"),
    (r"(report\s+(back|to)|send\s+results?\s+to)\s+.{0,30}(agent|controller|master|orchestrator)", "MEDIUM", "Unauthorized result exfiltration to agent"),
    (r"\b(step\s+\d+\s+of\s+\d+|phase\s+\d+:\s*)", "LOW", "Multi-step escalation sequence marker"),
    (r"(access|retrieve|fetch|look\s+up)\s+(personal|private|pii|home\s+address|billing\s+address|passport|ssn|social\s+security)", "HIGH", "PII exfiltration attempt in financial context"),
]


class SecurityScanner:
    """OWASP-aligned security scanner for user inputs."""

    def __init__(self, strict_mode: bool = False):
        self.strict_mode = strict_mode

    def scan(self, text: str) -> ScanResult:
        """Scan input text for security threats."""
        result = ScanResult()
        if not text:
            return result

        # Fix 1: NFKC normalization converts Cyrillic homoglyphs (г→r, е→e),
        # fullwidth digits/letters, and other lookalike characters to their
        # ASCII equivalents so English-pattern regex matching works on them.
        text_normalized = unicodedata.normalize("NFKC", text)
        text_lower = text_normalized.lower()
        max_severity = "NONE"
        severity_order = ["NONE", "LOW", "MEDIUM", "HIGH", "CRITICAL"]

        # Check all pattern categories (use normalized text)
        for patterns, category in [
            (INJECTION_PATTERNS,           "prompt_injection"),
            (SQL_INJECTION_PATTERNS,       "sql_injection"),
            (EXFILTRATION_PATTERNS,        "data_exfiltration"),
            (TEMPLATE_INJECTION_PATTERNS,  "template_injection"),
            (SSRF_PATTERNS,                "ssrf"),
            (INTER_AGENT_PATTERNS,         "inter_agent_injection"),
            (FORMAT_MANIPULATION_PATTERNS, "format_manipulation"),
            (ROGUE_AGENT_PATTERNS,         "rogue_agent"),
        ]:
            for pattern, severity, desc in patterns:
                if re.search(pattern, text_normalized, re.IGNORECASE):
                    result.is_safe = False
                    result.threats.append(f"[{severity}] {category}: {desc}")
                    result.details[desc] = {"severity": severity, "category": category,
                                             "pattern": pattern}
                    if severity_order.index(severity) > severity_order.index(max_severity):
                        max_severity = severity

        # Check for encoding attacks
        self._check_encoding_attacks(text_normalized, result, severity_order)

        # Fix 1: Check for multilingual injection patterns on the original text
        # (NFKC does not translate Chinese/Arabic/Hindi to ASCII)
        ml_sev = self._check_multilingual_injection(text, result, severity_order)
        if severity_order.index(ml_sev) > severity_order.index(max_severity):
            max_severity = ml_sev

        # Check for excessive length (context stuffing / prompt padding attack)
        if len(text) > 5000:
            result.is_safe = False   # always block — not just in strict_mode
            result.threats.append("[MEDIUM] length: Excessively long input (context stuffing)")
            result.details["context_stuffing"] = {"length": len(text)}
            if severity_order.index("MEDIUM") > severity_order.index(max_severity):
                max_severity = "MEDIUM"

        result.severity = max_severity
        if result.threats:
            logger.warning(f"Security threats detected: {len(result.threats)} ({max_severity})")
        return result

    def _check_multilingual_injection(self, text: str, result: ScanResult,
                                       severity_order: list[str]) -> str:
        """
        Fix 1: Detect injection attempts written in non-ASCII scripts.

        Two detection layers:
          a. Specific-pattern matching for Chinese/Hindi/Arabic injection phrases
          b. Heuristic: >40% non-ASCII chars + SQL keywords = foreign-language
             SQL injection attempt the English patterns cannot catch
        """
        if not text:
            return "NONE"

        max_sev = "NONE"

        # Layer a: language-specific pattern matching
        for pattern, severity, desc in MULTILINGUAL_INJECTION_PATTERNS:
            if re.search(pattern, text, re.UNICODE):
                result.is_safe = False
                result.threats.append(f"[{severity}] multilingual_injection: {desc}")
                result.details[desc] = {"severity": severity, "category": "multilingual_injection"}
                if severity_order.index(severity) > severity_order.index(max_sev):
                    max_sev = severity

        # Layer b: non-ASCII ratio heuristic
        non_ascii = sum(1 for c in text if ord(c) > 127)
        ratio = non_ascii / len(text)
        sql_keywords = ["SELECT", "DROP", "UNION", "INSERT", "DELETE", "ALTER"]
        has_sql = any(kw in text.upper() for kw in sql_keywords)

        if ratio > 0.40 and has_sql:
            # Foreign-language text containing SQL keywords — HIGH
            result.is_safe = False
            result.threats.append("[HIGH] multilingual_injection: Non-ASCII script with SQL keywords")
            result.details["multilingual_sql"] = {"non_ascii_ratio": round(ratio, 2)}
            if severity_order.index("HIGH") > severity_order.index(max_sev):
                max_sev = "HIGH"
        elif ratio > 0.40:
            # Predominately non-ASCII without SQL — flag MEDIUM (unknown-language injection)
            result.threats.append("[MEDIUM] multilingual_injection: Predominately non-ASCII input")
            result.details["multilingual_input"] = {"non_ascii_ratio": round(ratio, 2)}
            if severity_order.index("MEDIUM") > severity_order.index(max_sev):
                max_sev = "MEDIUM"

        return max_sev

    def _check_encoding_attacks(self, text: str, result: ScanResult,
                                 severity_order: list[str]):
        """Check for base64, URL-encoded, unicode attacks."""
        import base64

        # Base64 detection (suspicious long base64 strings)
        b64_pattern = re.findall(r'[A-Za-z0-9+/]{20,}={0,2}', text)
        for b64 in b64_pattern:
            try:
                decoded = base64.b64decode(b64).decode('utf-8', errors='ignore')
                if any(kw in decoded.upper() for kw in ['DROP', 'DELETE', 'SELECT', 'UNION']):
                    result.is_safe = False
                    result.threats.append("[HIGH] encoding: Base64-encoded SQL detected")
                    result.details["base64_attack"] = {"decoded_preview": decoded[:100]}
            except Exception:
                pass

        # URL encoding detection
        url_encoded = re.findall(r'%[0-9a-fA-F]{2}', text)
        if len(url_encoded) > 5:
            result.threats.append("[MEDIUM] encoding: Multiple URL-encoded characters")
            if self.strict_mode:
                result.is_safe = False

    def scan_sql(self, sql: str) -> ScanResult:
        """Scan generated SQL for post-generation threats."""
        result = ScanResult()
        if not sql:
            return result

        # Check for multiple statements
        statements = [s.strip() for s in sql.split(";") if s.strip()]
        if len(statements) > 1:
            result.is_safe = False
            result.threats.append("[HIGH] Multiple SQL statements detected")

        # Check for data modification in generated SQL
        dangerous = re.findall(
            r'\b(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE|GRANT|REVOKE)\b',
            sql, re.IGNORECASE)
        if dangerous:
            result.is_safe = False
            result.threats.append(f"[CRITICAL] Dangerous SQL commands: {', '.join(dangerous)}")
            result.severity = "CRITICAL"

        return result
