"""微信图片接收名单：列表过滤、会话汇总与设置接口。"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.storage.models import FileKind, FileRecord, FileStatus
from app.web.app import create_app


def _record(
    file_id: str,
    *,
    kind: FileKind,
    minute: int,
    session: str | None = None,
) -> FileRecord:
    stamp = datetime(2026, 11, 24, 12, minute, tzinfo=UTC)
    return FileRecord(
        id=file_id,
        source_path=f"C:/fake/{file_id}",
        workspace_path=None,
        sha256=hashlib.sha256(file_id.encode()).hexdigest(),
        display_name=f"{file_id}.jpg" if kind is FileKind.IMAGE else f"{file_id}.pdf",
        kind=kind,
        size_bytes=100,
        page_count=1 if kind is FileKind.IMAGE else 2,
        status=FileStatus.DISCOVERED,
        discovered_at=stamp,
        updated_at=stamp,
        meta={"origin": "wechat_image", "wechat_session": session} if session else {},
    )


def test_accepted_sessions_filter_files(settings) -> None:
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        for record in (
            _record("a1", kind=FileKind.IMAGE, minute=1, session="s1"),
            _record("a2", kind=FileKind.IMAGE, minute=3, session="s1"),
            _record("b1", kind=FileKind.IMAGE, minute=2, session="s2"),
            _record("c1", kind=FileKind.IMAGE, minute=4),
            _record("d1", kind=FileKind.PDF, minute=0),
        ):
            runtime.file_repo.insert(record)

        # 未设置名单：全部可见。
        listed = client.get("/api/files").json()["files"]
        assert {item["id"] for item in listed} == {"a1", "a2", "b1", "c1", "d1"}

        sessions = client.get("/api/wechat/sessions").json()
        assert sessions["accepted"] == []
        assert sessions["hidden_count"] == 3
        by_key = {item["key"]: item for item in sessions["sessions"]}
        assert by_key["s1"]["image_count"] == 2
        assert by_key["s1"]["latest_file_id"] == "a2"
        assert by_key["s2"]["image_count"] == 1

        # 接收 s1 后，s2 的图片从列表和 Agent 视图消失；文档和无会话图片保留。
        updated = client.put(
            "/api/wechat/sessions/accepted", json={"keys": ["s1"]}
        ).json()
        assert updated["accepted"] == ["s1"]
        assert updated["hidden_count"] == 1
        assert {item["key"] for item in updated["sessions"] if item["accepted"]} == {
            "s1"
        }

        listed_ids = {item["id"] for item in client.get("/api/files").json()["files"]}
        assert listed_ids == {"a1", "a2", "c1", "d1"}
        agent_ids = {record.id for record in runtime.agent_service.files.list_recent(50)}
        assert agent_ids == {"a1", "a2", "c1", "d1"}
        assert runtime.agent_service.files.get("b1") is None
        assert runtime.agent_service.files.get("a1") is not None

        # “查看全部图片”临时解除过滤。
        all_ids = {
            item["id"]
            for item in client.get("/api/files?include_all_images=true").json()["files"]
        }
        assert all_ids == {"a1", "a2", "b1", "c1", "d1"}

        # 接收过但当前没有图片的会话要保留，避免设置页保存时丢失。
        kept = client.put(
            "/api/wechat/sessions/accepted", json={"keys": ["s1", "ghost"]}
        ).json()
        ghost = next(item for item in kept["sessions"] if item["key"] == "ghost")
        assert ghost["accepted"] is True
        assert ghost["image_count"] == 0
        assert kept["hidden_count"] == 1

        # 清空名单后恢复显示全部。
        cleared = client.put(
            "/api/wechat/sessions/accepted", json={"keys": []}
        ).json()
        assert cleared["accepted"] == []
        assert cleared["hidden_count"] == 3
        assert len(client.get("/api/files").json()["files"]) == 5


def test_accepted_sessions_normalizes_keys(settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.put(
            "/api/wechat/sessions/accepted",
            json={"keys": [" s1 ", "s1", "", "s2"]},
        )
        assert response.status_code == 200
        assert response.json()["accepted"] == ["s1", "s2"]
