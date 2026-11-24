from __future__ import annotations

import json
from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient

from app.web.app import create_app


def _pdf(path: Path, text: str, pages: int = 1) -> Path:
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 72 + index * 24), f"{text} {index + 1}")
    document.save(path)
    document.close()
    return path


def _confirm_payload(client: TestClient, session: str) -> dict:
    reply = client.post(
        "/api/chat", json={"message": "打印", "session_id": session}
    ).json()
    assert reply["action"] == "show_confirm", reply
    return {
        "session_id": session,
        "file_ids": reply["file_ids"],
        "options": reply["options"],
        "confirmation_token": reply["confirmation_token"],
        "idempotency_key": reply["confirmation_token"],
    }


def test_print_job_end_to_end(settings, tmp_path) -> None:
    source_a = _pdf(tmp_path / "a.pdf", "AAA", pages=2)
    source_b = _pdf(tmp_path / "b.pdf", "BBB", pages=1)

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        runtime.ingest_service.ingest(source_a)
        runtime.ingest_service.ingest(source_b)

        payload = _confirm_payload(client, "flow")
        assert len(payload["file_ids"]) == 2

        response = client.post("/api/print/jobs", json=payload)
        assert response.status_code == 200, response.text
        job = response.json()
        assert job["status"] == "submitted"

        job_dir = settings.mock_printer_path / "output" / job["id"]
        assert (job_dir / "document.pdf").is_file()
        assert (job_dir / "job.json").is_file()
        with pymupdf.open(job_dir / "document.pdf") as document:
            assert document.page_count == 3

        payload_json = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        assert payload_json["status"] == "submitted"
        assert payload_json["options"]["copies"] == 1

        # 重复确认（令牌已失效）仍由幂等键返回同一个任务。
        again = client.post("/api/print/jobs", json=payload)
        assert again.status_code == 200
        assert again.json()["id"] == job["id"]
        assert len(client.get("/api/print/jobs").json()) == 1


def test_print_job_printer_failure(settings, tmp_path) -> None:
    source = _pdf(tmp_path / "a.pdf", "AAA")

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        runtime.ingest_service.ingest(source)
        settings.mock_printer_path.joinpath("printer_state.json").write_text(
            json.dumps({"state": "paper_out", "message": ""}), encoding="utf-8"
        )

        payload = _confirm_payload(client, "offline")
        response = client.post("/api/print/jobs", json=payload)
        assert response.status_code == 200, response.text
        job = response.json()
        assert job["status"] == "failed"
        assert "缺纸" in (job["error"] or "")


def test_print_job_rejects_expired_token(settings, tmp_path) -> None:
    source = _pdf(tmp_path / "a.pdf", "AAA")

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        runtime.ingest_service.ingest(source)
        payload = _confirm_payload(client, "expired")
        payload["confirmation_token"] = "0" * 32
        response = client.post("/api/print/jobs", json=payload)
        assert response.status_code == 409
        assert "过期" in response.json()["detail"]
