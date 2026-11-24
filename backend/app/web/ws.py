"""WebSocket 状态推送。"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app import __version__

logger = logging.getLogger(__name__)

router = APIRouter()


@router.websocket("/ws/events")
async def event_stream(websocket: WebSocket) -> None:
    runtime = getattr(websocket.app.state, "runtime", None)
    if runtime is None:
        await websocket.close(code=1013, reason="服务正在启动")
        return

    await websocket.accept()
    queue = runtime.events.subscribe()
    try:
        await websocket.send_json({"type": "hello", "service": "didi-print", "version": __version__})
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=25)
                await websocket.send_json(event)
            except TimeoutError:
                await websocket.send_json({"type": "ping"})
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass
    finally:
        runtime.events.unsubscribe(queue)
