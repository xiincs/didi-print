"""AI 判断替代手动接收名单：非学习内容默认收起，查看全部时显示。"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.imagepipe.edit_plan import ImageAIResult
from app.storage.models import FileKind, FileRecord, FileStatus
from app.web.app import create_app


def _record(
    file_id: str,
    *,
    kind: FileKind,
    minute: int,
    ai: ImageAIResult | None = None,
    session: str | None = None,
) -> FileRecord:
    stamp = datetime(2026, 11, 24, 12, minute, tzinfo=UTC)
    meta: dict = {"origin": "wechat_image", "wechat_session": session}
    if ai is not None:
        meta["image_ai"] = ai.to_dict()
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
        meta=meta,
    )


def _ai(verdict: str, status: str = "ready") -> ImageAIResult:
    return ImageAIResult(
        status=status,
        verdict=verdict,
        reason="测试",
        confidence=0.9,
        summary={"other": "非学习内容", "clean": "无需优化"}.get(
            verdict, "已整理"
        ),
    )


def test_ai_review_filters_other_images(settings) -> None:
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        for record in (
            _record("a1", kind=FileKind.IMAGE, minute=1, ai=_ai("printable"), session="s1"),
            _record("a2", kind=FileKind.IMAGE, minute=3, ai=_ai("printable"), session="s1"),
            _record(
                "b1",
                kind=FileKind.IMAGE,
                minute=2,
                ai=_ai("other", "rejected"),
                session="s2",
            ),
            _record("c1", kind=FileKind.IMAGE, minute=4, ai=_ai("clean")),
            _record(
                "p1",
                kind=FileKind.IMAGE,
                minute=5,
                ai=ImageAIResult(status="queued", activity="正在打开图片"),
            ),
            _record("d1", kind=FileKind.PDF, minute=0),
        ):
            runtime.file_repo.insert(record)

        listed = client.get("/api/files").json()
        assert {item["id"] for item in listed["files"]} == {
            "a1",
            "a2",
            "c1",
            "p1",
            "d1",
        }
        assert listed["hidden_image_count"] == 1

        all_files = client.get("/api/files?include_all_images=true").json()
        assert {item["id"] for item in all_files["files"]} == {
            "a1",
            "a2",
            "b1",
            "c1",
            "p1",
            "d1",
        }
        by_id = {item["id"]: item for item in all_files["files"]}
        assert by_id["b1"]["image"]["hidden"] is True
        assert by_id["b1"]["image"]["summary"] == "非学习内容"
        assert by_id["c1"]["image"]["verdict"] == "clean"
        assert by_id["p1"]["image"]["analyzed"] is False
        assert by_id["p1"]["image"]["ai_status"] == "queued"
        # 首页用它显示 Agent 当前正在做什么。
        assert by_id["p1"]["image"]["activity"] == "正在打开图片"

        # Agent 的“打印最新”视图也不能看到非学习内容。
        agent_ids = {record.id for record in runtime.agent_service.files.list_recent(50)}
        assert agent_ids == {"a1", "a2", "c1", "p1", "d1"}
        assert runtime.agent_service.files.get("b1") is None
        assert runtime.agent_service.files.get("a1") is not None

        # 不再有手动接收名单接口。
        assert client.get("/api/wechat/sessions").status_code == 404
