"""
Agent activity log — persistent JSONL audit trail for API + scheduler events.
Used for daily digest emails, Sheets tab "Agent_History", and GET /api/activity.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None  # type: ignore

logger = logging.getLogger(__name__)

_DEFAULT_PATH = os.getenv("AGENT_ACTIVITY_LOG", "./agent_activity.jsonl")
_MAX_FILE_BYTES = int(os.getenv("AGENT_ACTIVITY_LOG_MAX_BYTES", str(20 * 1024 * 1024)))


class AgentActivityLog:
    """Thread-safe append-only JSONL log."""

    def __init__(self, path: Optional[str] = None):
        self.path = Path(path or os.getenv("AGENT_ACTIVITY_LOG", _DEFAULT_PATH))
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch()

    def log(
        self,
        event_type: str,
        source: str,
        title: str,
        detail: Optional[dict[str, Any]] = None,
        *,
        ok: bool = True,
    ) -> dict[str, Any]:
        """Append one event. Returns the record written."""
        rec = {
            "ts": datetime.utcnow().isoformat() + "Z",
            "event_type": event_type,
            "source": source,
            "title": title[:500],
            "ok": ok,
            "detail": detail or {},
        }
        line = json.dumps(rec, default=str) + "\n"
        with self._lock:
            try:
                if self.path.stat().st_size > _MAX_FILE_BYTES:
                    self._rotate()
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError as exc:
                logger.error(f"Activity log write failed: {exc}")
        return rec

    def _rotate(self) -> None:
        bak = self.path.with_suffix(".jsonl.bak")
        try:
            if bak.exists():
                bak.unlink()
            self.path.rename(bak)
            self.path.touch()
            logger.warning("Activity log rotated (size limit)")
        except OSError:
            pass

    def read_tail(self, limit: int = 200) -> list[dict]:
        """Return the last `limit` events (newest last)."""
        if not self.path.exists():
            return []
        lines: list[str] = []
        with self._lock:
            try:
                text = self.path.read_text(encoding="utf-8")
            except OSError:
                return []
        for line in text.splitlines():
            line = line.strip()
            if line:
                lines.append(line)
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def events_for_date(self, d: date) -> list[dict]:
        """All events whose ts starts with YYYY-MM-DD (UTC prefix)."""
        prefix = d.isoformat()
        return [e for e in self.read_tail(5000) if str(e.get("ts", "")).startswith(prefix)]

    def events_for_local_date(self, d: date, tz_name: str) -> list[dict]:
        """Events whose timestamp falls on `d` in the given timezone."""
        if ZoneInfo is None:
            return self.events_for_date(d)
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            return self.events_for_date(d)
        out: list[dict] = []
        for e in self.read_tail(8000):
            ts = str(e.get("ts", ""))
            try:
                raw = ts.replace("Z", "+00:00")
                dt = datetime.fromisoformat(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt.astimezone(tz).date() == d:
                    out.append(e)
            except (ValueError, TypeError):
                continue
        return out

    def summarize_local_day(self, d: date, tz_name: str) -> dict[str, Any]:
        events = self.events_for_local_date(d, tz_name)
        by_type: dict[str, int] = defaultdict(int)
        for e in events:
            by_type[e.get("event_type", "unknown")] += 1
        return {
            "date": d.isoformat(),
            "timezone": tz_name,
            "total_events": len(events),
            "by_type": dict(by_type),
            "events": events,
        }


_log: Optional[AgentActivityLog] = None


def get_activity_log() -> AgentActivityLog:
    global _log
    if _log is None:
        _log = AgentActivityLog()
    return _log


def reset_activity_log_for_tests(path: Optional[str] = None) -> None:
    """Test helper: point log at a temp file."""
    global _log
    _log = AgentActivityLog(path) if path else AgentActivityLog()
