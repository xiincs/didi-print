"""打印准备流水线：把多个入库文件按提交顺序合成一个可打印 PDF。

- PDF：校验后直接参与合并；
- Word：交给 :class:`~app.docpipe.service.DocPipeline` 转 PDF；
- 图片：连续图片作为一组交给 :class:`~app.imagepipe.pipeline.ImagePipeline`
  合成（每张一页）；
- 最后统一合并，并按 ``page_range`` 裁剪页码。
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings
from app.docpipe.base import ConversionResult, ConverterError
from app.docpipe.pdf import PdfAnalysisError
from app.docpipe.service import DocPipeline
from app.imagepipe.pipeline import ImageInput, ImagePipeline, ImagePipelineError
from app.printing.base import ColorMode, Orientation, PrintOptions
from app.storage.models import FileKind, FileRecord

logger = logging.getLogger(__name__)


class PrintPrepareError(RuntimeError):
    """准备打印文件失败；消息面向家人，可直接展示。"""


@dataclass(frozen=True)
class PreparedPrint:
    pdf_path: Path
    page_count: int
    warnings: list[str] = field(default_factory=list)


def parse_page_range(text: str, total_pages: int) -> list[int]:
    """把 ``1-3,5`` 解析为 0 基页码列表。

    支持中文逗号/顿号；空字符串表示全部页面；非法输入抛
    :class:`PrintPrepareError`。
    """
    if total_pages <= 0:
        raise PrintPrepareError("没有可打印的页面。")

    cleaned = text.replace("，", ",").replace("、", ",").strip()
    if not cleaned:
        return list(range(total_pages))

    pages: list[int] = []
    seen: set[int] = set()
    for chunk in cleaned.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            if "-" in chunk:
                start_text, end_text = chunk.split("-", 1)
                start, end = int(start_text), int(end_text)
            else:
                start = end = int(chunk)
        except ValueError as exc:
            raise PrintPrepareError(
                f"页码“{chunk}”看不懂，请写成“1-3,5”这样。"
            ) from exc

        if start > end:
            start, end = end, start
        for page in range(start, end + 1):
            if not 1 <= page <= total_pages:
                raise PrintPrepareError(
                    f"页码 {page} 超出了范围（这份文件共 {total_pages} 页）。"
                )
            if page not in seen:
                seen.add(page)
                pages.append(page - 1)

    if not pages:
        raise PrintPrepareError("页码范围没有选中任何页面。")
    return pages


class PrintPipeline:
    def __init__(
        self,
        settings: Settings,
        docs: DocPipeline,
        images: ImagePipeline,
    ) -> None:
        self.settings = settings
        self.docs = docs
        self.images = images

    def prepare(
        self,
        records: Sequence[FileRecord],
        options: PrintOptions,
        *,
        work_dir: Path | None = None,
    ) -> PreparedPrint:
        if not records:
            raise PrintPrepareError("没有选择要打印的文件。")

        work_dir = work_dir or (self.settings.data_path / "print_ready" / uuid.uuid4().hex)
        work_dir.mkdir(parents=True, exist_ok=True)

        parts: list[Path] = []
        warnings: list[str] = []
        image_run: list[ImageInput] = []

        def flush_images() -> None:
            if not image_run:
                return
            target = work_dir / f"images_{len(parts):02d}.pdf"
            grayscale = False if options.color is ColorMode.COLOR else None
            try:
                result = self.images.process_items(
                    list(image_run), target, grayscale=grayscale
                )
            except ImagePipelineError as exc:
                raise PrintPrepareError(str(exc)) from exc
            warnings.extend(result.warnings)
            parts.append(result.pdf_path)
            image_run.clear()

        for record in records:
            path = self._workspace_path(record)
            if record.kind is FileKind.IMAGE:
                image_run.append(ImageInput.from_record(path, record.meta))
                continue

            flush_images()
            if record.kind is FileKind.PDF:
                parts.append(self._validated_pdf(record, path))
            elif record.kind is FileKind.WORD:
                converted = self._convert_word(record, path, work_dir, len(parts))
                warnings.extend(converted.warnings)
                parts.append(converted.pdf_path)
            else:
                raise PrintPrepareError(
                    f"“{record.display_name}”这种文件还不能打印，"
                    "请先转换成 PDF 再放进来。"
                )

        flush_images()
        if not parts:
            raise PrintPrepareError("没有可以打印的内容。")

        output = work_dir / "print.pdf"
        page_count = self._merge(
            parts,
            output,
            options.page_range,
            orientation=options.orientation,
            reverse_order=options.reverse_order,
        )
        logger.info(
            "打印 PDF 已准备：%s（%d 页，%d 个片段）", output, page_count, len(parts)
        )
        return PreparedPrint(pdf_path=output, page_count=page_count, warnings=warnings)

    # ---------- 单个文件 ----------

    @staticmethod
    def _workspace_path(record: FileRecord) -> Path:
        if not record.workspace_path:
            raise PrintPrepareError(
                f"“{record.display_name}”还没有准备好，请重新放入文件。"
            )
        path = Path(record.workspace_path)
        if not path.is_file():
            raise PrintPrepareError(
                f"“{record.display_name}”的文件已经不在工作区，请重新放入。"
            )
        return path

    def _validated_pdf(self, record: FileRecord, path: Path) -> Path:
        try:
            info = self.docs.analyze(path)
        except PdfAnalysisError as exc:
            raise PrintPrepareError(
                f"“{record.display_name}”打不开：{exc}"
            ) from exc
        if info.encrypted:
            raise PrintPrepareError(
                f"“{record.display_name}”有密码，暂时不能直接打印；"
                "请另存为无密码 PDF 后重试。"
            )
        if info.page_count <= 0:
            raise PrintPrepareError(f"“{record.display_name}”没有可打印的页面。")
        return path

    def _convert_word(
        self,
        record: FileRecord,
        path: Path,
        work_dir: Path,
        index: int,
    ) -> ConversionResult:
        try:
            return self.docs.to_pdf(path, work_dir / f"convert_{index:02d}")
        except ConverterError as exc:
            raise PrintPrepareError(
                f"“{record.display_name}”转换失败：{exc}"
            ) from exc

    # ---------- 合并 ----------

    @staticmethod
    def _merge(
        parts: list[Path],
        output: Path,
        page_range: str | None,
        *,
        orientation: Orientation = Orientation.PORTRAIT,
        reverse_order: bool = False,
    ) -> int:
        try:
            import pymupdf
        except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确提示
            raise PrintPrepareError("缺少 PyMuPDF，无法合成打印文件。") from exc

        merged = pymupdf.open()
        try:
            for part in parts:
                with pymupdf.open(part) as document:
                    if document.needs_pass:
                        raise PrintPrepareError(
                            "有 PDF 需要密码，暂时不能打印；请另存为无密码 PDF。"
                        )
                    merged.insert_pdf(document)
            pages = (
                parse_page_range(page_range, merged.page_count)
                if page_range
                else list(range(merged.page_count))
            )
            if reverse_order:
                pages.reverse()
            if page_range or reverse_order:
                merged.select(pages)
            if orientation is Orientation.LANDSCAPE:
                for page in merged:
                    if page.rect.width < page.rect.height:
                        page.set_rotation((page.rotation + 90) % 360)
            if merged.page_count <= 0:
                raise PrintPrepareError("合成后的 PDF 没有页面。")
            output.parent.mkdir(parents=True, exist_ok=True)
            merged.save(output, garbage=3, deflate=True)
            return merged.page_count
        except PrintPrepareError:
            raise
        except Exception as exc:
            raise PrintPrepareError(f"合成打印文件失败：{exc}") from exc
        finally:
            merged.close()
