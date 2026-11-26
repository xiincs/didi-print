"""微信图片的会话接收名单。

微信 4.x 把收到的图片放在 ``msg/attach/<会话>/<月份>/Img``，目录名是
不透明哈希，读不到群名。界面因此让家人按封面“接收”一个会话；接收名单
非空时，首页只显示名单内会话的图片，文档不受影响。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.runtime import AppRuntime
from app.watcher.wechat_detect import WechatDetection
from app.web.deps import RuntimeDep
from app.web.schemas import (
    AcceptedSessionsIn,
    WechatDetectionOut,
    WechatSessionOut,
    WechatSessionsOut,
)

router = APIRouter(prefix="/api/wechat", tags=["wechat"])

_MAX_KEY_LENGTH = 200


def _normalize_keys(keys: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in keys:
        key = raw.strip()
        if not key or len(key) > _MAX_KEY_LENGTH or key in seen:
            continue
        seen.add(key)
        result.append(key)
    return result


def _snapshot(runtime: AppRuntime) -> WechatSessionsOut:
    accepted = runtime.accepted_image_sessions()
    accepted_set = set(accepted)
    sessions: list[WechatSessionOut] = []
    hidden_count = 0

    for item in runtime.file_repo.list_image_sessions():
        key = str(item["key"])
        is_accepted = key in accepted_set
        count = int(item["image_count"])
        if not is_accepted:
            hidden_count += count
        sessions.append(
            WechatSessionOut(
                key=key,
                image_count=count,
                latest_at=item["latest_at"],
                latest_file_id=item["latest_file_id"],
                accepted=is_accepted,
            )
        )

    # 接收过但最近没有图片的会话（例如被 7 天清理策略清掉）也要返回，
    # 否则设置页保存时会把它从名单里丢掉，之后这个群的图片就被藏起来了。
    present = {session.key for session in sessions}
    for key in accepted:
        if key not in present:
            sessions.append(WechatSessionOut(key=key, image_count=0, accepted=True))

    return WechatSessionsOut(
        accepted=accepted,
        sessions=sessions,
        hidden_count=hidden_count,
    )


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


@router.get("/sessions", response_model=WechatSessionsOut)
def list_sessions(runtime: RuntimeDep) -> WechatSessionsOut:
    return _snapshot(runtime)


@router.put("/sessions/accepted", response_model=WechatSessionsOut)
def set_accepted_sessions(
    payload: AcceptedSessionsIn, runtime: RuntimeDep
) -> WechatSessionsOut:
    runtime.set_accepted_image_sessions(_normalize_keys(payload.keys))
    return _snapshot(runtime)
