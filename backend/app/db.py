from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import settings
from .models import CanonicalEvent, MarketplaceEvent


class LocalDatabase:
    """Thread-safe SQLite store for TTL caching, canonical events, mappings, and provider health."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or settings.database_path
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    value TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_cache_expires ON cache(expires_at)")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS canonical_events (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    start_time_utc TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS event_mappings (
                    canonical_event_id TEXT NOT NULL,
                    marketplace TEXT NOT NULL,
                    external_event_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    verified_at REAL NOT NULL,
                    PRIMARY KEY (canonical_event_id, marketplace)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS provider_health (
                    marketplace TEXT PRIMARY KEY,
                    last_success_at TEXT,
                    last_error_at TEXT,
                    last_error TEXT,
                    total_latency_ms REAL NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    request_count INTEGER NOT NULL DEFAULT 0,
                    error_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )

    def cache_get(self, key: str, allow_stale: bool = False) -> tuple[Any | None, bool, float | None]:
        """Return (value, is_stale, created_at_epoch)."""
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT value, created_at, expires_at FROM cache WHERE key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None, False, None
        is_stale = now > row["expires_at"]
        if is_stale and not allow_stale:
            return None, True, row["created_at"]
        try:
            return json.loads(row["value"]), is_stale, row["created_at"]
        except json.JSONDecodeError:
            return None, False, None

    def cache_set(self, key: str, value: Any, ttl_sec: int, category: str = "general") -> None:
        now = time.time()
        expires_at = now + max(1, ttl_sec)
        payload = json.dumps(value, default=str)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO cache (key, category, value, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    category = excluded.category,
                    value = excluded.value,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (key, category, payload, now, expires_at),
            )

    def cache_delete_prefix(self, prefix: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM cache WHERE key LIKE ?", (f"{prefix}%",))

    def cache_prune(self) -> int:
        now = time.time()
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM cache WHERE expires_at < ?", (now - 86400,))
            return cur.rowcount

    def save_canonical_event(self, event: CanonicalEvent) -> None:
        now = time.time()
        payload = event.model_dump_json()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO canonical_events (id, payload, start_time_utc, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    payload = excluded.payload,
                    start_time_utc = excluded.start_time_utc,
                    updated_at = excluded.updated_at
                """,
                (event.id, payload, event.start_time_utc.isoformat(), now),
            )
            for mkt, mapping in event.marketplace_mappings.items():
                self._conn.execute(
                    """
                    INSERT INTO event_mappings (canonical_event_id, marketplace, external_event_id, payload, confidence, verified_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(canonical_event_id, marketplace) DO UPDATE SET
                        external_event_id = excluded.external_event_id,
                        payload = excluded.payload,
                        confidence = excluded.confidence,
                        verified_at = excluded.verified_at
                    """,
                    (
                        event.id,
                        mkt,
                        mapping.external_event_id,
                        mapping.model_dump_json(),
                        mapping.matching_confidence,
                        now,
                    ),
                )

    def get_canonical_event(self, event_id: str) -> CanonicalEvent | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM canonical_events WHERE id = ?",
                (event_id,),
            ).fetchone()
            if not row:
                return None
            ev = CanonicalEvent.model_validate_json(row["payload"])
            m_rows = self._conn.execute(
                "SELECT marketplace, payload FROM event_mappings WHERE canonical_event_id = ?",
                (event_id,),
            ).fetchall()
            for mr in m_rows:
                ev.marketplace_mappings[mr["marketplace"]] = MarketplaceEvent.model_validate_json(mr["payload"])
            return ev

    def save_event_mapping(self, canonical_event_id: str, mapping: MarketplaceEvent) -> None:
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO event_mappings (canonical_event_id, marketplace, external_event_id, payload, confidence, verified_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_event_id, marketplace) DO UPDATE SET
                    external_event_id = excluded.external_event_id,
                    payload = excluded.payload,
                    confidence = excluded.confidence,
                    verified_at = excluded.verified_at
                """,
                (
                    canonical_event_id,
                    mapping.marketplace,
                    mapping.external_event_id,
                    mapping.model_dump_json(),
                    mapping.matching_confidence,
                    now,
                ),
            )

    def get_event_mapping(self, canonical_event_id: str, marketplace: str, max_age_sec: int | None = None) -> MarketplaceEvent | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload, verified_at FROM event_mappings WHERE canonical_event_id = ? AND marketplace = ?",
                (canonical_event_id, marketplace),
            ).fetchone()
        if not row:
            return None
        if max_age_sec is not None and (time.time() - row["verified_at"]) > max_age_sec:
            return None
        try:
            return MarketplaceEvent.model_validate_json(row["payload"])
        except Exception:
            return None

    def record_provider_result(self, marketplace: str, success: bool, latency_ms: int | None, error: str | None = None) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            if success:
                self._conn.execute(
                    """
                    INSERT INTO provider_health (marketplace, last_success_at, total_latency_ms, success_count, request_count, error_count)
                    VALUES (?, ?, ?, 1, 1, 0)
                    ON CONFLICT(marketplace) DO UPDATE SET
                        last_success_at = excluded.last_success_at,
                        total_latency_ms = total_latency_ms + excluded.total_latency_ms,
                        success_count = success_count + 1,
                        request_count = request_count + 1
                    """,
                    (marketplace, now_iso, float(latency_ms or 0)),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO provider_health (marketplace, last_error_at, last_error, request_count, error_count)
                    VALUES (?, ?, ?, 1, 1)
                    ON CONFLICT(marketplace) DO UPDATE SET
                        last_error_at = excluded.last_error_at,
                        last_error = excluded.last_error,
                        request_count = request_count + 1,
                        error_count = error_count + 1
                    """,
                    (marketplace, now_iso, (error or "")[:300]),
                )

    def get_provider_health(self, marketplace: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM provider_health WHERE marketplace = ?",
                (marketplace,),
            ).fetchone()
        if not row:
            return {
                "last_success_at": None,
                "last_error_at": None,
                "last_error": None,
                "avg_latency_ms": None,
                "request_count": 0,
                "error_count": 0,
            }
        sc = row["success_count"] or 0
        return {
            "last_success_at": row["last_success_at"],
            "last_error_at": row["last_error_at"],
            "last_error": row["last_error"],
            "avg_latency_ms": round(row["total_latency_ms"] / sc, 1) if sc > 0 else None,
            "request_count": row["request_count"] or 0,
            "error_count": row["error_count"] or 0,
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()


_db_instance: LocalDatabase | None = None


def get_db() -> LocalDatabase:
    global _db_instance
    if _db_instance is None:
        _db_instance = LocalDatabase()
    return _db_instance
