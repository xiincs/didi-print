"""微信目录探测。

图片不再需要手动选择接收的群/会话：所有图片先由 AI 判断，非学习内容默认收起。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.watcher.wechat_detect import WechatDetection
from app.web.deps import RuntimeDep
from app.web.schemas import WechatDetectionOut

router = APIRouter(prefix="/api/wechat", tags=["wechat"])


def _detection_out(detection: WechatDetection) -> WechatDetectionOut:
    return WechatDetectionOut(
        available=detection.available,
        roots=[str(root) for root in detection.roots],
        account_count=len(detection.accounts),
        notes=list(detection.notes),
    )


@router.get("/detection", response_model=WechatDetectionOut)
def get_detection(runtime: RuntimeDep) -> WechatDetectionOut:
    return _detection_out(runtime.current_wechat_detection())


@router.post("/rescan", response_model=WechatDetectionOut)
def rescan_detection(runtime: RuntimeDep) -> WechatDetectionOut:
    return _detection_out(runtime.rescan_wechat())
