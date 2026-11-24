"""SQLite 连接与最小 schema 管理。

家庭规模的数据量很小，使用标准库 sqlite3 + WAL 即可；所有写入串行化在
进程内的锁里，避免多线程路由并发写冲突。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id              TEXT PRIMARY KEY,
    source_path     TEXT NOT NULL,
    workspace_path  TEXT,
    sha256          TEXT NOT NULL,
    display_name    TEXT NOT NULL,
    kind            TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    page_count      INTEGER,
    status          TEXT NOT NULL,
    error           TEXT,
    discovered_at   TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    last_printed_at TEXT,
    meta_json       TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_files_sha ON files(sha256);
CREATE INDEX IF NOT EXISTS idx_files_discovered ON files(discovered_at DESC);

CREATE TABLE IF NOT EXISTS print_jobs (
    id              TEXT PRIMARY KEY,
    file_ids_json   TEXT NOT NULL,
    backend         TEXT NOT NULL,
    printer_name    TEXT NOT NULL DEFAULT '',
    options_json    TEXT NOT NULL,
    status          TEXT NOT NULL,
    error           TEXT,
    idempotency_key TEXT UNIQUE,
    created_at      TEXT NOT NULL,
    submitted_at    TEXT,
    completed_at    TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_print_jobs_created ON print_jobs(created_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    meta_json  TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, created_at);

CREATE TABLE IF NOT EXISTS preferences (
    actor      TEXT NOT NULL,
    key        TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (actor, key)
);

CREATE TABLE IF NOT EXISTS devices (
    token_hash  TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    last_seen_at TEXT
);
"""


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path) if path != ":memory:" else path
        self._conn: sqlite3.Connection | None = None
        self.lock = threading.RLock()

    @property
    def connection(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("数据库尚未连接，请先调用 connect()")
        return self._conn

    def connect(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        if isinstance(self.path, Path):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            str(self.path),
            check_same_thread=False,
            timeout=15,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        return self._conn

    def initialize(self) -> None:
        with self.lock, self.connection:
            self.connection.executescript(SCHEMA)
            self.connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        logger.info("SQLite 初始化完成: %s", self.path)

    def healthy(self) -> bool:
        try:
            with self.lock:
                self.connection.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            logger.exception("SQLite 健康检查失败")
            return False

    def close(self) -> None:
        if self._conn is not None:
            with self.lock:
                self._conn.close()
                self._conn = None
