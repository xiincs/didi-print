"""图片打印流水线：Agent 计划 → 多页图片 → A4 PDF。

生产路径只使用 Agent 落库的 ``image_ai.plan`` 和用户手动调整；没有 Agent 结果
或 Agent 失败时按原图打印，不再用本地规则自动裁剪/增强。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from PIL import Image

from app.config import Settings
from app.imagepipe.adjust import pil_pages_to_pdf
from app.imagepipe.edit import render_image_pages
from app.imagepipe.edit_plan import (
    EditPlan,
    EffectivePlan,
    EnhancePlan,
    ImageAIResult,
    resolve_effective_plan,
)
from app.imagepipe.enhance import save_debug_image

logger = logging.getLogger(__name__)


class ImagePipelineError(RuntimeError):
    """整批图片都无法处理。"""


@dataclass(frozen=True)
class ImageInput:
    path: Path
    # 直接保存文件 meta，预览/打印共用同一份 image_ai + image_adjustment。
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_record(cls, path: Path, meta: dict[str, Any] | None) -> ImageInput:
        return cls(path=path, meta=meta or {})


@dataclass(frozen=True)
class ImageItemResult:
    source: Path
    ai: ImageAIResult | None
    page_paths: list[Path] = field(default_factory=list)
    error: str | None = None
    actions: list[str] = field(default_factory=list)

    @property
    def processed_path(self) -> Path | None:
        """兼容旧调用：返回第一页处理结果。"""
        return self.page_paths[0] if self.page_paths else None

    @property
    def page_count(self) -> int:
        return len(self.page_paths)


@dataclass(frozen=True)
class ImagePipelineResult:
    pdf_path: Path
    items: list[ImageItemResult]
    warnings: list[str] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return sum(item.page_count for item in self.items)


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
        """兼容旧调用：没有 meta 时按原图处理。"""
        inputs = [ImageInput(path=path) for path in image_paths]
        return self.process_items(
            inputs, output_pdf, grayscale=grayscale, enhance=enhance
        )

    def process_items(
        self,
        items: list[ImageInput],
        output_pdf: Path,
        *,
        grayscale: bool | None = None,
        enhance: bool | None = None,
    ) -> ImagePipelineResult:
        if not items:
            raise ImagePipelineError("没有可打印的图片。")

        config = self.settings.image
        use_gray = config.grayscale_for_mono if grayscale is None else grayscale

        processed_dir = output_pdf.parent / "processed"
        processed_dir.mkdir(parents=True, exist_ok=True)

        results: list[ImageItemResult] = []
        pages: list[Image.Image] = []
        warnings: list[str] = []

        for index, item in enumerate(items, start=1):
            effective = resolve_effective_plan(item.meta, settings=self.settings)
            plan = effective.plan
            if enhance is False:
                plan = replace(plan, enhance=EnhancePlan())
            if effective.original:
                plan = EditPlan.identity()
            ai = effective.ai

            try:
                rendered = render_image_pages(
                    item.path,
                    plan,
                    effective.page_plans,
                    manual_corners=(
                        None if effective.original else effective.manual_corners
                    ),
                    max_long_edge=config.max_long_edge_px,
                    grayscale=use_gray,
                    enhance=enhance is not False,
                )
            except Exception:
                logger.exception("图片处理失败，按原图处理: %s", item.path)
                try:
                    rendered = render_image_pages(
                        item.path,
                        EditPlan.identity(),
                        (),
                        max_long_edge=config.max_long_edge_px,
                        grayscale=use_gray,
                        enhance=enhance is not False,
                    )
                    warnings.append(f"{item.path.name}：AI 整理失败，已按原图打印。")
                    effective = EffectivePlan(
                        plan=EditPlan.identity(),
                        adjustment=effective.adjustment,
                        original=True,
                        ai=ai,
                    )
                except Exception as exc:
                    results.append(
                        ImageItemResult(
                            source=item.path,
                            ai=ai,
                            error=f"处理失败：{exc}",
                        )
                    )
                    warnings.append(f"{item.path.name} 处理失败，已跳过。")
                    continue

            page_paths: list[Path] = []
            for page_index, page in enumerate(rendered, start=1):
                processed_path = (
                    processed_dir / f"{output_pdf.stem}_p{index:02d}_{page_index}.jpg"
                )
                save_debug_image(page, processed_path)
                page_paths.append(processed_path)
                pages.append(page)

            results.append(
                ImageItemResult(
                    source=item.path,
                    ai=ai,
                    page_paths=page_paths,
                    actions=effective.actions,
                )
            )
            if ai is not None:
                warnings.extend(
                    f"{item.path.name}：{warning}" for warning in ai.warnings
                )
            if ai is not None and ai.status == "failed" and ai.error:
                warnings.append(
                    f"{item.path.name}：AI 整理未完成，"
                    + (
                        "已按当前效果打印。"
                        if not effective.plan.is_identity
                        else "已按原图打印。"
                    )
                )
            if ai is None:
                warnings.append(f"{item.path.name}：还没完成 AI 识别，已按原图打印。")

        if not pages:
            raise ImagePipelineError("这批图片都无法处理，请重新拍照或发送原图。")

        pil_pages_to_pdf(
            pages,
            output_pdf,
            dpi=config.target_dpi,
            margin_mm=config.margin_mm,
            grayscale=use_gray,
        )
        for page in pages:
            page.close()
        logger.info("图片合成 PDF: %s (%d 页)", output_pdf, len(pages))
        return ImagePipelineResult(pdf_path=output_pdf, items=results, warnings=warnings)
