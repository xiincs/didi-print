"""生成本地演示文件并入库，便于检查 UI 与聊天流程。

用法（在仓库根目录，使用后端虚拟环境）：
    backend\\.venv\\Scripts\\python.exe scripts\\seed-demo.py

可选环境变量：
    DIDI_PRINT_CONFIG   指定 config.yaml
    DIDI_PRINT_DATA_DIR 指定数据目录（与运行中的服务保持一致）

生成内容：2 页 PDF、1 张图片、1 个最小 DOCX。重复运行会按 SHA-256 去重。
这些文件只用于本机开发检查，请勿放入真实作业。
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import pymupdf  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.ingest.service import IngestError, IngestService  # noqa: E402
from app.paths import ensure_runtime_dirs  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.storage.repository import FileRepository  # noqa: E402


def _cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for font_path in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/NotoSansSC-VF.ttf",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
    ):
        if Path(font_path).is_file():
            return ImageFont.truetype(font_path, size)
    return ImageFont.load_default()


def build_pdf(path: Path) -> None:
    document = pymupdf.open()
    try:
        for index in (1, 2):
            page = document.new_page()
            page.insert_text(
                (72, 100), f"数学作业 第 {index} 页", fontname="china-s", fontsize=24
            )
            page.insert_text(
                (72, 150), "1 + 1 = 2", fontname="china-s", fontsize=18
            )
            page.insert_text(
                (72, 190), "请家长检查后签字", fontname="china-s", fontsize=14
            )
        document.save(path)
    finally:
        document.close()


def build_image(path: Path) -> None:
    image = Image.new("RGB", (1240, 1754), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    title_font = _cjk_font(52)
    body_font = _cjk_font(44)
    draw.rectangle([50, 50, 1190, 1704], outline=(40, 40, 40), width=4)
    draw.text((90, 100), "语文作业", fill=(0, 0, 0), font=title_font)
    draw.text((90, 190), "静夜思 · 李白", fill=(40, 40, 40), font=body_font)
    for index, line in enumerate(
        ["床前明月光", "疑是地上霜", "举头望明月", "低头思故乡"]
    ):
        draw.text((130, 300 + index * 110), line, fill=(0, 0, 0), font=body_font)
    image.save(path, quality=92)


def build_docx(path: Path) -> None:
    """最小可打开的 DOCX，避免引入 python-docx 依赖。"""
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
    relationships = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
    document = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>英语单词作业（演示）</w:t></w:r></w:p>
    <w:p><w:r><w:t>apple　banana　orange</w:t></w:r></w:p>
  </w:body>
</w:document>"""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", relationships)
        archive.writestr("word/document.xml", document)


def main() -> int:
    parser = argparse.ArgumentParser(description="为滴滴打印生成本地演示文件")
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
    ingest = IngestService(settings, files)
    existing_names = {record.display_name for record in files.list_recent(limit=1000)}

    created = 0
    with tempfile.TemporaryDirectory(prefix="didi-demo-") as staging:
        root = Path(staging)
        candidates = [
            ("数学作业.pdf", build_pdf),
            ("语文作业.png", build_image),
            ("英语单词.docx", build_docx),
        ]
        for name, builder in candidates:
            if name in existing_names:
                print(f"[已存在] {name}")
                continue
            path = root / name
            builder(path)
            try:
                result = ingest.ingest(path, origin="demo")
            except IngestError as exc:
                print(f"[跳过] {name}: {exc}")
                continue
            marker = "已存在" if result.duplicate else "已入库"
            print(f"[{marker}] {name} -> {result.record.id} ({result.record.kind.value})")
            created += 0 if result.duplicate else 1

    database.close()
    print(f"\n完成：新增 {created} 个演示文件。")
    print(f"数据目录：{settings.data_path}")
    print("如果服务正在运行，刷新页面即可看到；模拟打印状态见 README。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
