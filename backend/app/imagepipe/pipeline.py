"""图片打印流水线：排序 → 质量检查 → 温和增强 → A4 PDF。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings
from app.imagepipe.enhance import enhance_mild, open_image, resize_long_edge, save_debug_image
from app.imagepipe.quality import QualityReport, assess_image
from app.imagepipe.to_pdf import images_to_pdf

logger = logging.getLogger(__name__)


class ImagePipelineError(RuntimeError):
    """整批图片都无法处理。"""


@dataclass(frozen=True)
class ImageItemResult:
    source: Path
    report: QualityReport | None
    processed_path: Path | None = None
    error: str | None = None


@dataclass(frozen=True)
class ImagePipelineResult:
    pdf_path: Path
    items: list[ImageItemResult]
    warnings: list[str] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return sum(1 for item in self.items if item.processed_path is not None)


class ImagePipeline:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def process(
        self,
        image_paths: list[Path],
        output_pdf: Path,
        *,
        grayscale: bool | None = None,
        enhance: bool | None = None,
    ) -> ImagePipelineResult:
        if not image_paths:
            raise ImagePipelineError("没有可打印的图片。")

        config = self.settings.image
        use_gray = config.grayscale_for_mono if grayscale is None else grayscale
        use_enhance = config.enhance if enhance is None else enhance

        processed_dir = output_pdf.parent / "processed"
        processed_dir.mkdir(parents=True, exist_ok=True)

        items: list[ImageItemResult] = []
        processed_paths: list[Path] = []
        warnings: list[str] = []

        for index, source in enumerate(image_paths, start=1):
            try:
                report = assess_image(source)
            except Exception as exc:
                logger.warning("图片读取失败 %s: %s", source.name, exc)
                items.append(
                    ImageItemResult(source=source, report=None, error=f"图片打不开：{exc}")
                )
                warnings.append(f"{source.name} 无法读取，已跳过。")
                continue

            try:
                image = open_image(source)
                image = resize_long_edge(image, config.max_long_edge_px)
                if use_enhance:
                    image = enhance_mild(image, grayscale=use_gray)
                elif use_gray:
                    image = image.convert("L")
                processed_path = processed_dir / f"{output_pdf.stem}_p{index:02d}.jpg"
                save_debug_image(image, processed_path)
                image.close()
            except Exception as exc:
                logger.exception("图片处理失败 %s", source)
                items.append(
                    ImageItemResult(source=source, report=report, error=f"处理失败：{exc}")
                )
                warnings.append(f"{source.name} 处理失败，已跳过。")
                continue

            items.append(
                ImageItemResult(source=source, report=report, processed_path=processed_path)
            )
            processed_paths.append(processed_path)
            warnings.extend(f"{source.name}：{message}" for message in report.warnings)

        if not processed_paths:
            raise ImagePipelineError("这批图片都无法处理，请重新拍照或发送原图。")

        images_to_pdf(
            processed_paths,
            output_pdf,
            dpi=config.target_dpi,
            margin_mm=config.margin_mm,
            grayscale=use_gray,
        )
        logger.info("图片合成 PDF: %s (%d 页)", output_pdf, len(processed_paths))
        return ImagePipelineResult(pdf_path=output_pdf, items=items, warnings=warnings)
