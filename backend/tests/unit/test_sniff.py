from __future__ import annotations

from pathlib import Path

from app.ingest.sniff import sniff
from app.storage.models import FileKind


def test_valid_pdf(tmp_path: Path) -> None:
    path = tmp_path / "作业.pdf"
    path.write_bytes(b"%PDF-1.7\n1 0 obj\n")
    result = sniff(path, max_bytes=1024)
    assert result.ok
    assert result.kind is FileKind.PDF


def test_rejects_empty_and_disguised(tmp_path: Path) -> None:
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    assert not sniff(empty, max_bytes=1024).ok

    disguised = tmp_path / "fake.pdf"
    disguised.write_bytes(b"hello")
    assert not sniff(disguised, max_bytes=1024).ok

    executable = tmp_path / "virus.exe"
    executable.write_bytes(b"MZ")
    assert not sniff(executable, max_bytes=1024).ok


def test_oversize(tmp_path: Path) -> None:
    path = tmp_path / "big.pdf"
    path.write_bytes(b"%PDF-1.7" + b"0" * 100)
    assert not sniff(path, max_bytes=50).ok
