"""Claude 채팅 API (/api/chat/...). 답변은 Server-Sent Events 로 흘려보냅니다."""

from __future__ import annotations

from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from msa.assistant.chat import MODEL_CHOICES, ChatService, sse
from msa.assistant.tools import TOOLS, ToolContext


class ChatIn(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=40)
    message: str = Field(min_length=1, max_length=8000)


class ResetIn(BaseModel):
    conversation_id: str = Field(max_length=40)


def register(app: FastAPI, rt, wealth, write_dep, client_factory=None) -> ChatService:
    chat = ChatService(ToolContext(rt, wealth), client_factory)
    app.state.chat = chat
    r = APIRouter(prefix="/api/chat")
    W = [Depends(write_dep)]

    @r.get("/status")
    async def status():
        return {
            "enabled": bool(chat.api_key),
            "model": chat.model,
            "models": [{"id": k, "label": v} for k, v in MODEL_CHOICES],
            "tools": [{"name": t.name, "label": t.label} for t in TOOLS],
            "mock": rt.settings.mock,
        }

    # 대화 내용이 담기므로 POST + 커스텀 헤더(X-MSA)로만 받습니다.
    @r.post("", dependencies=W)
    async def send(body: ChatIn):
        async def gen():
            async for ev in chat.stream(body.conversation_id, body.message.strip()):
                yield sse(ev)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @r.post("/reset", dependencies=W)
    async def reset(body: ResetIn):
        chat.reset(body.conversation_id)
        return {"ok": True}

    @r.post("/test", dependencies=W)
    async def test():
        return {"steps": await chat.test()}

    app.include_router(r)
    return chat
