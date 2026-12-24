"""
Chat endpoints.

POST /api/chat/stream answers as Server-Sent Events:
    data: {"type": "delta", "text": "…"}
    data: {"type": "done", "provider": "Gemini", "model": "…", "redacted": ["1 mobile number"]}
    data: {"type": "error", "message": "…"}

Citizen data (mobile, Aadhaar, PAN, e-mail, names of citizens with complaints) is removed from every
message before it leaves the office (app/services/redact.py); "redacted" says what was removed.
"""

import json
from collections import Counter
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.core.config import Settings, get_settings
from app.schemas.chat import ChatConfig, ChatReply, ChatRequest
from app.services.llm import LLMError, complete_chat, stream_chat
from app.services.prompts import MODES, TEMPERATURE, build_system_prompt
from app.services.redact import describe, redact

router = APIRouter(prefix='/chat', tags=['chat'])


def _messages(settings: Settings, request: ChatRequest) -> tuple[list[dict], list[str]]:
    """Prompt for the provider, with citizen data removed, and a description of what was removed."""
    system = build_system_prompt(settings, request.mode, request.language)
    found: Counter = Counter()
    messages = [{'role': 'system', 'content': system}]
    for m in request.messages:
        text, counts = redact(m.content)
        found.update(counts)
        messages.append({'role': m.role, 'content': text})
    return messages, describe(found)


def _sse(event: dict) -> str:
    return f'data: {json.dumps(event, ensure_ascii=False)}\n\n'


def _constituency_name() -> str:
    from app.api.routes.reference import constituency_profile
    p = constituency_profile()
    return f'{p["acNumber"]} – {p["name"]}' if p else ''


@router.get('/config', response_model=ChatConfig)
def chat_config() -> ChatConfig:
    settings = get_settings()
    return ChatConfig(
        configured=bool(settings.providers),
        providers=[p.name for p in settings.providers],
        constituency=_constituency_name(),
        modes=MODES,
    )


@router.post('', response_model=ChatReply)
async def chat(request: ChatRequest) -> ChatReply:
    settings = get_settings()
    messages, _ = await run_in_threadpool(_messages, settings, request)
    try:
        result = await complete_chat(
            settings.providers,
            messages,
            temperature=TEMPERATURE[request.mode],
            max_tokens=settings.llm_max_tokens,
            timeout=settings.timeout_for(settings.providers),
        )
    except LLMError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return ChatReply(reply=result.text, provider=result.provider, model=result.model)


@router.post('/stream')
async def chat_stream(request: ChatRequest) -> StreamingResponse:
    settings = get_settings()
    messages, redacted = await run_in_threadpool(_messages, settings, request)

    async def events() -> AsyncIterator[str]:
        last = None
        try:
            async for delta in stream_chat(
                settings.providers,
                messages,
                temperature=TEMPERATURE[request.mode],
                max_tokens=settings.llm_max_tokens,
                timeout=settings.timeout_for(settings.providers),
            ):
                last = delta
                yield _sse({'type': 'delta', 'text': delta.text})
            yield _sse({'type': 'done', 'provider': last.provider if last else '', 'model': last.model if last else '',
                        'redacted': redacted})
        except LLMError as error:
            yield _sse({'type': 'error', 'message': str(error)})

    return StreamingResponse(
        events(),
        media_type='text/event-stream',
        # Stop proxies (and the Vite dev proxy) from buffering the stream
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )
