"""
Client for OpenAI-compatible chat completion APIs (Gemini, Groq, OpenRouter,
Ollama, …). Providers are tried in order: if one fails before sending any text
(bad key, quota, outage), the next one is used.
"""

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from app.core.config import LLMProvider

log = logging.getLogger(__name__)


class LLMError(Exception):
    """No provider could answer."""


@dataclass
class Delta:
    text: str
    provider: str
    model: str


def _request_body(provider: LLMProvider, messages: list[dict], temperature: float, max_tokens: int, stream: bool) -> dict:
    return {
        'model': provider.model,
        'messages': messages,
        'temperature': temperature,
        'max_tokens': max_tokens,
        'stream': stream,
    }


def _headers(provider: LLMProvider) -> dict[str, str]:
    return {'Authorization': f'Bearer {provider.api_key or "none"}', 'Content-Type': 'application/json'}


def _describe(error: Exception) -> str:
    if isinstance(error, httpx.HTTPStatusError):
        return f'HTTP {error.response.status_code}'
    return type(error).__name__


async def stream_chat(
    providers: list[LLMProvider],
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    timeout: float,
) -> AsyncIterator[Delta]:
    """Yield text deltas from the first provider that responds."""
    if not providers:
        raise LLMError('No language model is configured. Add an API key to Politex-Backend/.env.')

    failures: list[str] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10)) as client:
        for provider in providers:
            started = False
            try:
                async with client.stream(
                    'POST',
                    f'{provider.base_url.rstrip("/")}/chat/completions',
                    headers=_headers(provider),
                    json=_request_body(provider, messages, temperature, max_tokens, stream=True),
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.startswith('data:'):
                            continue
                        data = line[5:].strip()
                        if data == '[DONE]':
                            break
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        choices = chunk.get('choices') or []
                        text = (choices[0].get('delta') or {}).get('content') if choices else None
                        if text:
                            started = True
                            yield Delta(text=text, provider=provider.name, model=provider.model)
                if started:
                    return
                failures.append(f'{provider.name}: empty reply')
            except (httpx.HTTPError, httpx.StreamError) as error:
                if started:
                    # Text already reached the user; switching providers mid-answer would garble it
                    raise LLMError(f'{provider.name} stopped mid-answer ({_describe(error)}).') from error
                log.warning('LLM provider %s failed: %s', provider.name, _describe(error))
                failures.append(f'{provider.name}: {_describe(error)}')

    raise LLMError('The language model is unavailable (' + '; '.join(failures) + '). Try again shortly.')


async def complete_chat(
    providers: list[LLMProvider],
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    timeout: float,
) -> Delta:
    """Whole reply at once (same fallback rules)."""
    parts: list[str] = []
    last: Delta | None = None
    async for delta in stream_chat(providers, messages, temperature=temperature, max_tokens=max_tokens, timeout=timeout):
        parts.append(delta.text)
        last = delta
    assert last is not None
    return Delta(text=''.join(parts), provider=last.provider, model=last.model)
