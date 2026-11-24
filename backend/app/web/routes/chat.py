"""对话接口：规则/PydanticAI Agent → 回复，并持久化会话。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query

from app.agent.schemas import AgentReply
from app.storage.models import ChatMessageRecord
from app.utils.time import utcnow
from app.web.deps import RuntimeDep
from app.web.schemas import ChatHistoryItem, ChatHistoryOut, ChatRequest

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("", response_model=AgentReply)
async def chat(payload: ChatRequest, runtime: RuntimeDep) -> AgentReply:
    session_id = payload.session_id.strip() or "default"
    now = utcnow()
    runtime.chat_repo.add(
        ChatMessageRecord(
            id=uuid.uuid4().hex,
            session_id=session_id,
            role="user",
            content=payload.message,
            created_at=now,
        )
    )
    reply = await runtime.agent_service.handle(payload.message, session_id)
    runtime.chat_repo.add(
        ChatMessageRecord(
            id=uuid.uuid4().hex,
            session_id=session_id,
            role="assistant",
            content=reply.message,
            created_at=utcnow(),
            meta={
                "intent": reply.intent.value,
                "action": reply.action.value,
                "file_ids": reply.file_ids,
            },
        )
    )
    return reply


@router.get("/history", response_model=ChatHistoryOut)
def history(
    runtime: RuntimeDep,
    session_id: str = Query(default="default", max_length=128),
    limit: int = Query(default=100, ge=1, le=500),
) -> ChatHistoryOut:
    records = runtime.chat_repo.list_for_session(session_id, limit=limit)
    return ChatHistoryOut(messages=[ChatHistoryItem.from_record(record) for record in records])


@router.post("/reset")
def reset(
    runtime: RuntimeDep,
    session_id: str = Query(default="default", max_length=128),
) -> dict:
    runtime.agent_service.state_for(session_id).reset()
    return {"ok": True, "message": "已清空当前待确认状态，文件不会被删除。"}
