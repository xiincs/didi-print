from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from app.docpipe.service import DocPipeline
from app.imagepipe.pipeline import ImagePipeline
from app.printing.base import PrintOptions
from app.printing.prepare import PrintPipeline, PrintPrepareError, parse_page_range
from app.storage.models import FileKind, FileRecord, FileStatus
from app.utils.time import utcnow


def _pdf(path: Path, text: str, pages: int = 1) -> Path:
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 72 + index * 24), f"{text} {index + 1}")
    document.save(path)
    document.close()
    return path


def _image(path: Path) -> Path:
    Image.new("RGB", (800, 600), "white").save(path)
    return path


def _record(path: Path, kind: FileKind, name: str) -> FileRecord:
    now = utcnow()
    return FileRecord(
        id=name,
        source_path=str(path),
        workspace_path=str(path),
        sha256="0" * 64,
        display_name=name,
        kind=kind,
        size_bytes=path.stat().st_size,
        status=FileStatus.DISCOVERED,
        discovered_at=now,
        updated_at=now,
    )


def _pipeline(settings) -> PrintPipeline:
    return PrintPipeline(settings, DocPipeline(settings), ImagePipeline(settings))


def test_merge_preserves_order(settings, tmp_path) -> None:
    first = _pdf(tmp_path / "a.pdf", "AAA")
    second = _pdf(tmp_path / "b.pdf", "BBB")
    image = _image(tmp_path / "c.png")
    records = [
        _record(first, FileKind.PDF, "a.pdf"),
        _record(image, FileKind.IMAGE, "c.png"),
        _record(second, FileKind.PDF, "b.pdf"),
    ]

    prepared = _pipeline(settings).prepare(records, PrintOptions())

    assert prepared.page_count == 3
    with pymupdf.open(prepared.pdf_path) as document:
        assert "AAA" in document[0].get_text()
        assert document[1].get_text().strip() == ""
        assert "BBB" in document[2].get_text()


def test_page_range_selects_pages(settings, tmp_path) -> None:
    source = _pdf(tmp_path / "a.pdf", "PAGE", pages=3)
    prepared = _pipeline(settings).prepare(
        [_record(source, FileKind.PDF, "a.pdf")],
        PrintOptions(page_range="2-3"),
    )
    assert prepared.page_count == 2


def test_reverse_order(settings, tmp_path) -> None:
    source = _pdf(tmp_path / "a.pdf", "PAGE", pages=3)
    prepared = _pipeline(settings).prepare(
        [_record(source, FileKind.PDF, "a.pdf")],
        PrintOptions(reverse_order=True),
    )
    assert prepared.page_count == 3
    with pymupdf.open(prepared.pdf_path) as document:
        texts = [document[index].get_text() for index in range(3)]
    assert "PAGE 3" in texts[0]
    assert "PAGE 2" in texts[1]
    assert "PAGE 1" in texts[2]


def test_reverse_order_with_page_range(settings, tmp_path) -> None:
    source = _pdf(tmp_path / "a.pdf", "PAGE", pages=5)
    prepared = _pipeline(settings).prepare(
        [_record(source, FileKind.PDF, "a.pdf")],
        PrintOptions(page_range="1-3,5", reverse_order=True),
    )
    assert prepared.page_count == 4
    with pymupdf.open(prepared.pdf_path) as document:
        texts = [document[index].get_text() for index in range(4)]
    assert "PAGE 5" in texts[0]
    assert "PAGE 3" in texts[1]
    assert "PAGE 2" in texts[2]
    assert "PAGE 1" in texts[3]


def test_parse_page_range() -> None:
    assert parse_page_range("1-3,5", 5) == [0, 1, 2, 4]
    assert parse_page_range("2，2、3", 3) == [1, 2]
    assert parse_page_range("", 2) == [0, 1]
    with pytest.raises(PrintPrepareError):
        parse_page_range("0", 3)
    with pytest.raises(PrintPrepareError):
        parse_page_range("4", 3)
    with pytest.raises(PrintPrepareError):
        parse_page_range("abc", 3)


def test_missing_workspace_file(settings, tmp_path) -> None:
    missing = tmp_path / "gone.pdf"
    record = _record(_pdf(tmp_path / "keep.pdf", "X"), FileKind.PDF, "gone.pdf")
    record = record.model_copy(update={"workspace_path": str(missing)})
    with pytest.raises(PrintPrepareError):
        _pipeline(settings).prepare([record], PrintOptions())


def test_unsupported_kind(settings, tmp_path) -> None:
    source = tmp_path / "x.bin"
    source.write_bytes(b"data")
    record = _record(source, FileKind.OTHER, "x.bin")
    with pytest.raises(PrintPrepareError):
        _pipeline(settings).prepare([record], PrintOptions())
