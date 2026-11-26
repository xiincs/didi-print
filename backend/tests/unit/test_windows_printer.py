from __future__ import annotations

from pathlib import Path

import pytest

from app.printing import windows as windows_module
from app.printing.base import (
    BackendJobState,
    PrinterCapabilities,
    PrinterError,
    PrinterState,
    PrinterStatus,
    PrintOptions,
)
from app.printing.windows import WindowsPrinter


def _status(state: PrinterState, queue: int | None, message: str = "") -> PrinterStatus:
    return PrinterStatus(
        backend="windows",
        printer_name="HP LaserJet M1005",
        state=state,
        message=message,
        queue_jobs=queue,
    )


@pytest.fixture()
def printer(settings) -> WindowsPrinter:
    settings.print.backend = "windows"
    settings.print.printer_name = "HP LaserJet M1005"
    return WindowsPrinter(settings)


def test_job_state_completed_when_queue_empty(printer, monkeypatch) -> None:
    monkeypatch.setattr(
        windows_module,
        "query_status",
        lambda name: _status(PrinterState.ONLINE, 0),
    )

    state = printer.job_state("job-1")

    assert state.state is BackendJobState.COMPLETED
    assert "清空" in state.message


def test_job_state_printing_when_queue_has_jobs(printer, monkeypatch) -> None:
    monkeypatch.setattr(
        windows_module,
        "query_status",
        lambda name: _status(PrinterState.ONLINE, 2),
    )

    assert printer.job_state("job-1").state is BackendJobState.PRINTING


def test_job_state_unknown_when_queue_unreadable(printer, monkeypatch) -> None:
    monkeypatch.setattr(
        windows_module,
        "query_status",
        lambda name: _status(PrinterState.UNKNOWN, None),
    )

    assert printer.job_state("job-1").state is BackendJobState.UNKNOWN


def test_job_state_offline_with_empty_queue_does_not_claim_completion(
    printer, monkeypatch
) -> None:
    monkeypatch.setattr(
        windows_module,
        "query_status",
        lambda name: _status(PrinterState.OFFLINE, 0, "打印机脱机"),
    )

    state = printer.job_state("job-1")

    assert state.state is BackendJobState.UNKNOWN
    assert "脱机" in state.message


def test_submit_blocks_offline_printer(printer, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        windows_module,
        "query_status",
        lambda name: _status(PrinterState.OFFLINE, 0, "打印机脱机，检查 USB 线和电源。"),
    )
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")

    with pytest.raises(PrinterError) as excinfo:
        printer.submit(pdf, PrintOptions(), "job-1")

    assert "脱机" in str(excinfo.value)


def test_submit_blocks_paper_out(printer, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        windows_module,
        "query_status",
        lambda name: _status(PrinterState.PAPER_OUT, 1, "打印机缺纸，请放入 A4 纸。"),
    )
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")

    with pytest.raises(PrinterError) as excinfo:
        printer.submit(pdf, PrintOptions(), "job-1")

    assert "缺纸" in str(excinfo.value)


def test_status_query_is_cached(printer, monkeypatch) -> None:
    calls = 0

    def fake_query(name: str) -> PrinterStatus:
        nonlocal calls
        calls += 1
        return _status(PrinterState.ONLINE, 0)

    monkeypatch.setattr(windows_module, "query_status", fake_query)

    printer.status()
    printer.status()

    assert calls == 1


def test_capabilities_query_is_cached(printer, monkeypatch) -> None:
    calls = 0

    def fake_query(name: str) -> PrinterCapabilities:
        nonlocal calls
        calls += 1
        return PrinterCapabilities(backend="windows", printer_name=name)

    monkeypatch.setattr(windows_module, "query_capabilities", fake_query)

    printer.capabilities()
    printer.capabilities()

    assert calls == 1
