"""
Chat endpoints.

POST /api/chat/stream answers as Server-Sent Events:
    data: {"type": "delta", "text": "…"}
    data: {"type": "done", "provider": "Gemini", "model": "…"}
    data: {"type": "error", "message": "…"}
"""

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.core.config import Settings, get_settings
from app.schemas.chat import ChatConfig, ChatReply, ChatRequest
from app.services.llm import LLMError, complete_chat, stream_chat
from app.services.prompts import MODES, TEMPERATURE, build_system_prompt

router = APIRouter(prefix='/chat', tags=['chat'])


def _messages(settings: Settings, request: ChatRequest) -> list[dict]:
    system = build_system_prompt(settings, request.mode, request.language)
    return [{'role': 'system', 'content': system}] + [m.model_dump() for m in request.messages]


def _sse(event: dict) -> str:
    return f'data: {json.dumps(event, ensure_ascii=False)}\n\n'


@router.get('/config', response_model=ChatConfig)
def chat_config() -> ChatConfig:
    settings = get_settings()
    return ChatConfig(
        configured=bool(settings.providers),
        providers=[p.name for p in settings.providers],
        constituency=settings.constituency_name,
        modes=MODES,
    )


@router.post('', response_model=ChatReply)
async def chat(request: ChatRequest) -> ChatReply:
    settings = get_settings()
    try:
        result = await complete_chat(
            settings.providers,
            _messages(settings, request),
            temperature=TEMPERATURE[request.mode],
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_seconds,
        )
    except LLMError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return ChatReply(reply=result.text, provider=result.provider, model=result.model)


@router.post('/stream')
async def chat_stream(request: ChatRequest) -> StreamingResponse:
    settings = get_settings()

    async def events() -> AsyncIterator[str]:
        last = None
        try:
            async for delta in stream_chat(
                settings.providers,
                _messages(settings, request),
                temperature=TEMPERATURE[request.mode],
                max_tokens=settings.llm_max_tokens,
                timeout=settings.llm_timeout_seconds,
            ):
                last = delta
                yield _sse({'type': 'delta', 'text': delta.text})
            yield _sse({'type': 'done', 'provider': last.provider if last else '', 'model': last.model if last else ''})
        except LLMError as error:
            yield _sse({'type': 'error', 'message': str(error)})

    return StreamingResponse(
        events(),
        media_type='text/event-stream',
        # Stop proxies (and the Vite dev proxy) from buffering the stream
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )
