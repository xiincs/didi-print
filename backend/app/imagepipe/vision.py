"""可选的 DeepSeek 视觉辅助。

只在本机规则难以判断的“横拍单页文档”上使用：
- 图片会降采样到约 1024px、JPEG 压缩后再上传，减少 token；
- 关闭 ``image.vision_assist`` 后完全不联网，全部本机处理；
- 任何失败都返回 ``None``，调用方按本机分析结果继续，不阻塞打印。
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.config import Settings
from app.imagepipe.enhance import open_image

logger = logging.getLogger(__name__)

_PROMPT = """仔细看照片里的书页文字，只输出 JSON：
{"page_count":1或2,"text_direction":"horizontal"或"vertical","rotation":0/90/180/270,"crop_to_page":true或false,"reason":"不超过30字"}
- text_direction 是照片里当前文字行的方向：从左到右横排=horizontal；从上到下竖排=vertical。
- rotation 是让正文变成正常从左到右阅读所需顺时针旋转角度。
- page_count=2 仅指左右并排两页；单页/上下排列算1。
- crop_to_page 表示是否有必要裁掉桌面/键盘等背景后再打印。"""


@dataclass(frozen=True)
class VisionHint:
    page_count: int
    rotation: int
    crop_to_page: bool
    text_direction: str
    reason: str


def _parse_hint(content: str) -> VisionHint | None:
    text = (content or "").strip()
    if not text:
        return None
    # 模型偶尔会包一层 ```json。
    match = re.search(r"\{.*\}", text, re.S)
    if match is not None:
        text = match.group(0)
    try:
        data = json.loads(text)
        page_count = int(data.get("page_count", 1))
        rotation = int(data.get("rotation", 0))
        if page_count not in {1, 2}:
            page_count = 1
        if rotation not in {0, 90, 180, 270}:
            rotation = 0
        crop = data.get("crop_to_page", False)
        if isinstance(crop, str):
            crop = crop.strip().lower() in {"true", "1", "yes", "是"}
        return VisionHint(
            page_count=page_count,
            rotation=rotation,
            crop_to_page=bool(crop),
            text_direction=str(data.get("text_direction", ""))[:20],
            reason=str(data.get("reason", ""))[:120],
        )
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def _prepare_image(path: Path, max_edge: int) -> str:
    image = open_image(path).convert("RGB")
    try:
        image.thumbnail((max_edge, max_edge))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=85)
        return base64.b64encode(buffer.getvalue()).decode("ascii")
    finally:
        image.close()


def analyze_with_vision(path: Path, settings: Settings) -> VisionHint | None:
    """调用 DeepSeek 视觉模型；不可用/失败时返回 None。"""
    if not settings.image.vision_assist:
        return None
    api_key = os.getenv(settings.agent.api_key_env, "").strip()
    if not api_key:
        logger.debug("未配置 %s，跳过视觉辅助", settings.agent.api_key_env)
        return None

    try:
        encoded = _prepare_image(path, settings.image.vision_max_edge_px)
        payload = {
            "model": settings.agent.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _PROMPT},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{encoded}",
                                "detail": "high",
                            },
                        },
                    ],
                }
            ],
            "temperature": 0,
            "max_tokens": 400,
            "response_format": {"type": "json_object"},
            # DeepSeek 默认开启思考模式；这里只要一个短 JSON，关掉省 token/延迟。
            "reasoning_effort": "none",
        }
        url = settings.agent.base_url.rstrip("/") + "/chat/completions"
        timeout = min(settings.agent.timeout_seconds, 20.0)
        response = httpx.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
            timeout=timeout,
        )
        response.raise_for_status()
        content = (
            response.json()
            .get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        hint = _parse_hint(content)
        if hint is not None:
            logger.info(
                "视觉辅助: pages=%s rotation=%s crop=%s (%s)",
                hint.page_count,
                hint.rotation,
                hint.crop_to_page,
                hint.reason,
            )
        return hint
    except Exception:
        logger.warning("视觉辅助失败，改用本机分析", exc_info=True)
        return None
