"""SQLite 仓储。当前实现文件、打印任务与消息三类最小读写。"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.storage.db import Database
from app.storage.models import (
    ChatMessageRecord,
    FileKind,
    FileRecord,
    FileStatus,
    PrintJobRecord,
    PrintJobStatus,
)
from app.utils.time import from_iso, to_iso, utcnow

logger = logging.getLogger(__name__)


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _load(value: str | None) -> dict:
    if not value:
        return {}
    loaded = json.loads(value)
    return loaded if isinstance(loaded, dict) else {}


class FileRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _row_to_model(row) -> FileRecord:
        return FileRecord(
            id=row["id"],
            source_path=row["source_path"],
            workspace_path=row["workspace_path"],
            sha256=row["sha256"],
            display_name=row["display_name"],
            kind=FileKind(row["kind"]),
            size_bytes=row["size_bytes"],
            page_count=row["page_count"],
            status=FileStatus(row["status"]),
            error=row["error"],
            discovered_at=from_iso(row["discovered_at"]) or utcnow(),
            updated_at=from_iso(row["updated_at"]) or utcnow(),
            last_printed_at=from_iso(row["last_printed_at"]),
            meta=_load(row["meta_json"]),
        )

    def insert(self, record: FileRecord) -> None:
        with self.db.lock, self.db.connection:
            self.db.connection.execute(
                """
                INSERT INTO files (
                    id, source_path, workspace_path, sha256, display_name, kind,
                    size_bytes, page_count, status, error, discovered_at,
                    updated_at, last_printed_at, meta_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.source_path,
                    record.workspace_path,
                    record.sha256,
                    record.display_name,
                    record.kind.value,
                    record.size_bytes,
                    record.page_count,
                    record.status.value,
                    record.error,
                    to_iso(record.discovered_at),
                    to_iso(record.updated_at),
                    to_iso(record.last_printed_at),
                    _dump(record.meta),
                ),
            )

    def get(self, file_id: str) -> FileRecord | None:
        with self.db.lock:
            row = self.db.connection.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        return self._row_to_model(row) if row else None

    def get_by_sha(self, sha256: str) -> FileRecord | None:
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT * FROM files WHERE sha256 = ?", (sha256,)
            ).fetchone()
        return self._row_to_model(row) if row else None

    def get_by_source_path(self, source_path: str) -> FileRecord | None:
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT * FROM files WHERE source_path = ? ORDER BY discovered_at DESC LIMIT 1",
                (source_path,),
            ).fetchone()
        return self._row_to_model(row) if row else None

    def list_recent(
        self,
        limit: int = 50,
        *,
        since: datetime | None = None,
        statuses: list[FileStatus] | None = None,
        image_sessions: list[str] | None = None,
    ) -> list[FileRecord]:
        """列出最近文件；``image_sessions`` 非 None 时只保留指定会话的微信图片。

        文档与没有会话标识的旧图片始终保留：文档路径里没有会话信息，
        旧图片无法归类，隐藏它们只会让用户找不到文件。
        """
        clauses: list[str] = []
        params: list[object] = []
        if since is not None:
            clauses.append("discovered_at >= ?")
            params.append(to_iso(since))
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(item.value for item in statuses)
        if image_sessions is not None:
            session = "json_extract(meta_json, '$.wechat_session')"
            clause = (
                f"(kind <> 'image' OR {session} IS NULL OR {session} = ''"
            )
            if image_sessions:
                placeholders = ",".join("?" for _ in image_sessions)
                clause += f" OR {session} IN ({placeholders})"
                params.extend(image_sessions)
            clauses.append(f"{clause})")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.db.lock:
            rows = self.db.connection.execute(
                f"SELECT * FROM files {where} ORDER BY discovered_at DESC LIMIT ?", params
            ).fetchall()
        return [self._row_to_model(row) for row in rows]

    def list_image_sessions(self) -> list[dict[str, Any]]:
        """汇总微信图片的会话：每张图数与最新文件，按最近时间倒序。"""
        with self.db.lock:
            rows = self.db.connection.execute(
                """
                SELECT id, discovered_at, meta_json
                  FROM files
                 WHERE kind = ? AND status <> ?
                 ORDER BY discovered_at DESC
                """,
                (FileKind.IMAGE.value, FileStatus.DELETED.value),
            ).fetchall()

        sessions: dict[str, dict[str, Any]] = {}
        for row in rows:
            key = _load(row["meta_json"]).get("wechat_session")
            if not isinstance(key, str) or not key:
                continue
            entry = sessions.get(key)
            if entry is None:
                sessions[key] = {
                    "key": key,
                    "image_count": 1,
                    "latest_at": row["discovered_at"],
                    "latest_file_id": row["id"],
                }
            else:
                entry["image_count"] += 1
        return list(sessions.values())

    def patch_meta(self, file_id: str, **updates: Any) -> dict[str, Any] | None:
        """合并少量 meta 字段（图片分析报告、单张调整设置等）。"""
        with self.db.lock, self.db.connection:
            row = self.db.connection.execute(
                "SELECT meta_json FROM files WHERE id = ?", (file_id,)
            ).fetchone()
            if row is None:
                return None
            meta = _load(row["meta_json"])
            meta.update(updates)
            self.db.connection.execute(
                "UPDATE files SET meta_json = ?, updated_at = ? WHERE id = ?",
                (_dump(meta), to_iso(utcnow()), file_id),
            )
        return meta

    def set_status(
        self,
        file_id: str,
        status: FileStatus,
        *,
        error: str | None = None,
        page_count: int | None = None,
    ) -> None:
        with self.db.lock, self.db.connection:
            self.db.connection.execute(
                """
                UPDATE files
                   SET status = ?, error = ?, page_count = COALESCE(?, page_count), updated_at = ?
                 WHERE id = ?
                """,
                (status.value, error, page_count, to_iso(utcnow()), file_id),
            )

    def mark_printed(self, file_ids: list[str], when: datetime | None = None) -> None:
        if not file_ids:
            return
        stamp = to_iso(when or utcnow())
        placeholders = ",".join("?" for _ in file_ids)
        with self.db.lock, self.db.connection:
            self.db.connection.execute(
                f"UPDATE files SET last_printed_at = ?, updated_at = ? WHERE id IN ({placeholders})",
                [stamp, stamp, *file_ids],
            )

    def count(self, status: FileStatus | None = None) -> int:
        with self.db.lock:
            if status is None:
                row = self.db.connection.execute("SELECT COUNT(*) AS n FROM files").fetchone()
            else:
                row = self.db.connection.execute(
                    "SELECT COUNT(*) AS n FROM files WHERE status = ?", (status.value,)
                ).fetchone()
        return int(row["n"]) if row else 0


class PrintJobRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _row_to_model(row) -> PrintJobRecord:
        return PrintJobRecord(
            id=row["id"],
            file_ids=json.loads(row["file_ids_json"]),
            backend=row["backend"],
            printer_name=row["printer_name"],
            options=_load(row["options_json"]),
            status=PrintJobStatus(row["status"]),
            error=row["error"],
            idempotency_key=row["idempotency_key"],
            created_at=from_iso(row["created_at"]) or utcnow(),
            submitted_at=from_iso(row["submitted_at"]),
            completed_at=from_iso(row["completed_at"]),
            attempts=row["attempts"],
        )

    def insert(self, record: PrintJobRecord) -> None:
        with self.db.lock, self.db.connection:
            self.db.connection.execute(
                """
                INSERT INTO print_jobs (
                    id, file_ids_json, backend, printer_name, options_json, status,
                    error, idempotency_key, created_at, submitted_at, completed_at, attempts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    _dump(record.file_ids),
                    record.backend,
                    record.printer_name,
                    _dump(record.options),
                    record.status.value,
                    record.error,
                    record.idempotency_key,
                    to_iso(record.created_at),
                    to_iso(record.submitted_at),
                    to_iso(record.completed_at),
                    record.attempts,
                ),
            )

    def get(self, job_id: str) -> PrintJobRecord | None:
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return self._row_to_model(row) if row else None

    def get_by_idempotency_key(self, key: str) -> PrintJobRecord | None:
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT * FROM print_jobs WHERE idempotency_key = ?", (key,)
            ).fetchone()
        return self._row_to_model(row) if row else None

    def update_status(
        self,
        job_id: str,
        status: PrintJobStatus,
        *,
        error: str | None = None,
        submitted_at: datetime | None = None,
        completed_at: datetime | None = None,
        attempts: int | None = None,
    ) -> None:
        with self.db.lock, self.db.connection:
            self.db.connection.execute(
                """
                UPDATE print_jobs
                   SET status = ?,
                       error = ?,
                       submitted_at = COALESCE(?, submitted_at),
                       completed_at = COALESCE(?, completed_at),
                       attempts = COALESCE(?, attempts)
                 WHERE id = ?
                """,
                (
                    status.value,
                    error,
                    to_iso(submitted_at),
                    to_iso(completed_at),
                    attempts,
                    job_id,
                ),
            )

    def list_recent(self, limit: int = 50) -> list[PrintJobRecord]:
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT * FROM print_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_model(row) for row in rows]

    def list_by_status(
        self, status: PrintJobStatus, limit: int = 50
    ) -> list[PrintJobRecord]:
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT * FROM print_jobs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status.value, limit),
            ).fetchall()
        return [self._row_to_model(row) for row in rows]


class ChatRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def add(self, record: ChatMessageRecord) -> None:
        with self.db.lock, self.db.connection:
            self.db.connection.execute(
                """
                INSERT INTO messages (id, session_id, role, content, created_at, meta_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.session_id,
                    record.role,
                    record.content,
                    to_iso(record.created_at),
                    _dump(record.meta),
                ),
            )

    def list_for_session(self, session_id: str, limit: int = 100) -> list[ChatMessageRecord]:
        with self.db.lock:
            rows = self.db.connection.execute(
                """
                SELECT * FROM (
                    SELECT * FROM messages
                     WHERE session_id = ?
                     ORDER BY created_at DESC
                     LIMIT ?
                ) ORDER BY created_at ASC
                """,
                (session_id, limit),
            ).fetchall()
        return [
            ChatMessageRecord(
                id=row["id"],
                session_id=row["session_id"],
                role=row["role"],
                content=row["content"],
                created_at=from_iso(row["created_at"]) or utcnow(),
                meta=_load(row["meta_json"]),
            )
            for row in rows
        ]


class PreferenceRepository:
    """按 actor/key 存放少量 JSON 偏好（如微信图片接收名单）。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, actor: str, key: str) -> Any | None:
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT value_json FROM preferences WHERE actor = ? AND key = ?",
                (actor, key),
            ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["value_json"])
        except (TypeError, ValueError):
            return None

    def set(self, actor: str, key: str, value: Any) -> None:
        with self.db.lock, self.db.connection:
            self.db.connection.execute(
                """
                INSERT INTO preferences (actor, key, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(actor, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (actor, key, _dump(value), to_iso(utcnow())),
            )


class VisibleFileCatalog:
    """给 Agent 的文件视图：隐藏未接收会话的微信图片。

    家人看到的列表和语音/文字指令操作的文件必须一致，否则“打印最新”
    可能打到工作群的图片。
    """

    def __init__(
        self,
        files: FileRepository,
        accepted_sessions: Callable[[], list[str]],
    ) -> None:
        self._files = files
        self._accepted = accepted_sessions

    def list_recent(self, limit: int = 50) -> list[FileRecord]:
        accepted = self._accepted()
        return self._files.list_recent(
            limit=limit,
            image_sessions=accepted if accepted else None,
        )

    def get(self, file_id: str) -> FileRecord | None:
        record = self._files.get(file_id)
        if record is None or record.kind is not FileKind.IMAGE:
            return record
        accepted = self._accepted()
        if not accepted:
            return record
        session = record.meta.get("wechat_session")
        if isinstance(session, str) and session and session not in accepted:
            return None
        return record
