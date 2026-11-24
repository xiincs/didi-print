"""提交一次模拟打印，用于检查打印任务落库、Mock 输出与异常提示。

用法（在仓库根目录，使用后端虚拟环境）：
    backend\\.venv\\Scripts\\python.exe scripts\\mock-print-demo.py --state online --copies 2

可选状态：online / offline / paper_out / jammed / toner_low / error。
脚本会优先使用最近一个 PDF；没有 PDF 时生成并入库一个演示 PDF。
运行中的服务会在“打印记录”页看到这条任务。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import pymupdf  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.ingest.service import IngestError, IngestService  # noqa: E402
from app.paths import ensure_runtime_dirs  # noqa: E402
from app.printing.base import PrintOptions  # noqa: E402
from app.printing.mock import MockPrinter  # noqa: E402
from app.printing.service import PrintService  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.storage.models import FileKind  # noqa: E402
from app.storage.repository import FileRepository, PrintJobRepository  # noqa: E402


def _make_pdf(path: Path) -> None:
    document = pymupdf.open()
    try:
        page = document.new_page()
        page.insert_text((72, 100), "模拟打印演示", fontname="china-s", fontsize=26)
        page.insert_text((72, 150), "Mock printer demo page", fontsize=16)
        document.save(path)
    finally:
        document.close()


def _latest_pdf(files: FileRepository):
    for record in files.list_recent(limit=200):
        if record.kind is not FileKind.PDF or not record.workspace_path:
            continue
        path = Path(record.workspace_path)
        if path.is_file():
            return record
    return None


async def _submit(
    settings,
    files: FileRepository,
    jobs: PrintJobRepository,
    record,
    copies: int,
):
    printer = MockPrinter(settings)
    service = PrintService(settings, printer, jobs, files)
    return await service.submit(
        Path(record.workspace_path),
        [record.id],
        PrintOptions(copies=copies),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="提交一次 Mock 打印演示")
    parser.add_argument(
        "--state",
        default="online",
        choices=["online", "offline", "paper_out", "jammed", "toner_low", "error"],
    )
    parser.add_argument("--copies", type=int, default=1, choices=range(1, 100))
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--data-dir", type=Path, default=None)
    args = parser.parse_args()

    settings = load_settings(args.config)
    if args.data_dir is not None:
        settings.storage.data_dir = args.data_dir
    ensure_runtime_dirs(settings)

    database = Database(settings.db_path)
    database.connect()
    database.initialize()
    files = FileRepository(database)
    jobs = PrintJobRepository(database)

    record = _latest_pdf(files)
    if record is None:
        with tempfile.TemporaryDirectory(prefix="didi-mock-print-") as staging:
            path = Path(staging) / "演示打印.pdf"
            _make_pdf(path)
            try:
                record = IngestService(settings, files).ingest(
                    path, origin="mock-demo"
                ).record
            except IngestError as exc:
                print(f"无法创建演示 PDF：{exc}")
                database.close()
                return 1

    state_file = settings.mock_printer_path / "printer_state.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(
        json.dumps({"state": args.state, "message": ""}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    job = asyncio.run(_submit(settings, files, jobs, record, args.copies))
    database.close()

    job_dir = settings.mock_printer_path / "output" / job.id
    print(f"文件：{record.display_name} ({record.id})")
    print(f"状态：{job.status.value}")
    if job.error:
        print(f"提示：{job.error}")
    print(f"任务：{job.id}")
    print(f"输出：{job_dir}")
    print(f"状态文件：{state_file}（检查完可改回 online）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
