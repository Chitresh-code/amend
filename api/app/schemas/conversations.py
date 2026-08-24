from datetime import datetime

from pydantic import BaseModel


class ConversationResponse(BaseModel):
    conversation_id: str
    title: str | None
    pinned: bool
    last_active_at: datetime


class ConversationTurnResponse(BaseModel):
    turn_index: int
    question: str
    answer: str
    created_at: datetime


class ConversationDetailResponse(ConversationResponse):
    turns: list[ConversationTurnResponse]


class ConversationUpdateRequest(BaseModel):
    pinned: bool | None = None
    title: str | None = None
