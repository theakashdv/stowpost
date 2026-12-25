"""SQLite metadata database, checksummed migration runner, and query helpers."""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from core.config import StowpostConfig


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Database:
    """Thread-safe SQLite metadata store with WAL mode, foreign keys, and schema migrations."""

    def __init__(self, config: StowpostConfig, migrations_dir: Path | None = None) -> None:
        self.config = config
        self.db_path = config.sqlite_path
        self.migrations_dir = migrations_dir or (Path(__file__).resolve().parents[2] / "migrations")
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def connect(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=30.0)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute("PRAGMA foreign_keys=ON;")
                conn.execute("PRAGMA busy_timeout=5000;")
                self._conn = conn
            return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self.connect()
            yield conn

    def migrate(self) -> list[str]:
        """Apply pending numbered SQL migrations with SHA-256 ledger verification."""
        applied_now: list[str] = []
        sql_files = sorted(self.migrations_dir.glob("*.sql"))
        if not sql_files:
            raise RuntimeError(f"No migration files found in {self.migrations_dir}")

        with self._lock:
            conn = self.connect()
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    checksum TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

            existing = {
                row["version"]: (row["name"], row["checksum"])
                for row in conn.execute("SELECT version, name, checksum FROM schema_migrations").fetchall()
            }

            for sql_file in sql_files:
                stem = sql_file.stem
                version_str, _, name = stem.partition("_")
                version = int(version_str)
                sql_text = sql_file.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql_text.encode("utf-8")).hexdigest()

                if version in existing:
                    prev_name, prev_checksum = existing[version]
                    if prev_checksum != checksum:
                        raise RuntimeError(
                            f"Migration checksum mismatch for v{version} ({prev_name}): "
                            f"expected {prev_checksum}, got {checksum}"
                        )
                    continue

                conn.executescript(sql_text)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                    (version, name or stem, checksum, utcnow_iso()),
                )
                conn.commit()
                applied_now.append(sql_file.name)

        return applied_now

    def integrity_check(self) -> bool:
        with self.read() as conn:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            fk_issues = conn.execute("PRAGMA foreign_key_check;").fetchall()
            return bool(row and row[0] == "ok" and not fk_issues)
