from typing import Literal

from pydantic import BaseModel, Field

ChatMode = Literal['assistant', 'analysis', 'narrative']
ReplyLanguage = Literal['auto', 'mr', 'hi', 'en']


class ChatMessage(BaseModel):
    role: Literal['user', 'assistant']
    content: str = Field(min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    mode: ChatMode = 'assistant'
    language: ReplyLanguage = 'auto'
    # Most recent turn last; older turns beyond the limit are dropped by the client
    messages: list[ChatMessage] = Field(min_length=1, max_length=30)


class ChatReply(BaseModel):
    reply: str
    provider: str
    model: str


class ModeInfo(BaseModel):
    id: ChatMode
    label: str
    description: str


class ChatConfig(BaseModel):
    """What the frontend needs to render the assistant."""

    configured: bool
    providers: list[str]
    constituency: str
    modes: list[ModeInfo]
