from __future__ import annotations

import json
from pathlib import Path

from app.printing.base import BackendJobState, PrintOptions
from app.printing.mock import MockPrinter


def _pdf(tmp_path: Path) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "doc.pdf"
    path.write_bytes(b"%PDF-1.7 mock")
    return path


def test_mock_submit_success(settings) -> None:
    printer = MockPrinter(settings)
    job = printer.submit(_pdf(settings.data_path), PrintOptions(copies=2), "job1")
    assert job.state is BackendJobState.SUBMITTED

    job_dir = settings.mock_printer_path / "output" / "job1"
    assert (job_dir / "document.pdf").is_file()
    payload = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    assert payload["options"]["copies"] == 2
    assert payload["status"] == "submitted"


def test_mock_injected_failure(settings) -> None:
    printer = MockPrinter(settings)
    printer.state_file.write_text(json.dumps({"state": "paper_out", "message": ""}), encoding="utf-8")
    job = printer.submit(_pdf(settings.data_path), PrintOptions(), "job2")
    assert job.state is BackendJobState.FAILED
    assert "缺纸" in job.message


def test_mock_cancel(settings) -> None:
    printer = MockPrinter(settings)
    printer.submit(_pdf(settings.data_path), PrintOptions(), "job3")
    assert printer.cancel("job3")
    assert printer.job_state("job3").state is BackendJobState.CANCELLED
