from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from models import TimelineEvent

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "session.db"


class SessionStore:
    """
    Crash-safe SQLite WAL session store.
    Automatically recovers all timeline events, CALL acks, and Crew Chat after restarts,
    and exports to .txt, .srt, .csv, or .json.
    """

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                timestamp_ms INTEGER NOT NULL,
                payload TEXT NOT NULL
            )
            """
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON events(timestamp_ms);")
        self._conn.commit()

    def upsert_event(self, evt: TimelineEvent) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO events (id, timestamp_ms, payload) VALUES (?, ?, ?)",
                (evt.id, evt.timestamp_ms, evt.model_dump_json()),
            )
            self._conn.commit()

    def list_events(self, limit: int = 500) -> list[TimelineEvent]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT payload FROM (SELECT timestamp_ms, payload FROM events ORDER BY timestamp_ms DESC LIMIT ?) ORDER BY timestamp_ms ASC",
                (limit,),
            )
            rows = cur.fetchall()
        out: list[TimelineEvent] = []
        for (payload,) in rows:
            try:
                out.append(TimelineEvent.model_validate_json(payload))
            except Exception:
                continue
        return out

    def get_event(self, event_id: str) -> Optional[TimelineEvent]:
        with self._lock:
            cur = self._conn.execute("SELECT payload FROM events WHERE id = ?", (event_id,))
            row = cur.fetchone()
        if not row:
            return None
        return TimelineEvent.model_validate_json(row[0])

    def clear_session(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM events")
            self._conn.commit()

    def export_text(self, fmt: str = "txt") -> tuple[str, str]:
        events = self.list_events(limit=5000)
        if fmt == "json":
            return json.dumps([e.model_dump() for e in events], ensure_ascii=False, indent=2), "application/json"

        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["timecode", "type", "channel", "direction", "sender", "original", "ko", "en", "keywords", "actions"])
            for e in events:
                writer.writerow(
                    [
                        e.timecode or self._fmt_ts(e.timestamp_ms),
                        e.type,
                        e.channel_name,
                        e.direction or "",
                        e.sender,
                        e.corrected_text or e.original_text,
                        e.translations.get("ko", ""),
                        e.translations.get("en", ""),
                        "; ".join(e.matched_keywords),
                        "; ".join(e.triggered_actions),
                    ]
                )
            return buf.getvalue(), "text/csv"

        if fmt == "srt":
            lines: list[str] = []
            idx = 1
            base_ms = events[0].timestamp_ms if events else int(time.time() * 1000)
            for e in events:
                if e.type != "transcript":
                    continue
                rel_start = max(0, e.timestamp_ms - base_ms)
                rel_end = rel_start + 3500
                text_body = e.corrected_text or e.original_text
                trans = e.translations.get("ko") or e.translations.get("en") or ""
                lines.append(str(idx))
                lines.append(f"{self._srt_time(rel_start)} --> {self._srt_time(rel_end)}")
                lines.append(f"[{e.channel_name}] {text_body}")
                if trans:
                    lines.append(trans)
                lines.append("")
                idx += 1
            return "\n".join(lines), "text/plain"

        # Default plain text
        out_lines: list[str] = []
        for e in events:
            ts = e.timecode or self._fmt_ts(e.timestamp_ms)
            tag = e.channel_name or e.type.upper()
            main = e.corrected_text or e.original_text
            trans_parts = [f"{k.upper()}: {v}" for k, v in e.translations.items()]
            line = f"[{ts}] [{tag}] {main}"
            if trans_parts:
                line += "  |  " + " / ".join(trans_parts)
            out_lines.append(line)
        return "\n".join(out_lines), "text/plain"

    @staticmethod
    def _fmt_ts(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000.0).strftime("%H:%M:%S")

    @staticmethod
    def _srt_time(ms: int) -> str:
        h, rem = divmod(ms, 3600000)
        m, rem = divmod(rem, 60000)
        s, ms_part = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms_part:03d}"

    def close(self) -> None:
        with self._lock:
            self._conn.close()
