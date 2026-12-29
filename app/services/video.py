"""
YouTube links in the assistant: the video is watched by Gemini (its own API can read a public YouTube video,
sound and picture, so Marathi speeches without captions work too), and what it says is added to the question.
So "create a counter narrative to <link>" answers what the video actually says.

- Title and channel come from YouTube's public oEmbed address (no key).
- The video is read at low resolution, the first hour at most: about 100 tokens a second, so a 10-minute
  speech costs a few paise. A video is read once and kept for an hour, so follow-up questions are free.
- Only public videos can be read; for a private, removed or age-restricted one the assistant is told it could
  not be opened and asks for the main points instead.
- Public material only: nothing from the office's records is sent with it.
"""

import logging
import re
import time
from dataclasses import dataclass

import httpx

from app.core.config import LLMProvider, get_settings

log = logging.getLogger(__name__)

_ID = r'([A-Za-z0-9_-]{11})'
_PATTERNS = [re.compile(p) for p in (
    rf'(?:https?://)?(?:www\.|m\.|music\.)?youtube\.com/watch\?(?:[^\s#]*&)?v={_ID}',
    rf'(?:https?://)?(?:www\.|m\.)?youtube\.com/(?:shorts|live|embed)/{_ID}',
    rf'(?:https?://)?youtu\.be/{_ID}',
)]
MAX_VIDEOS = 3
CACHE_SECONDS = 3600
LONGEST_SECONDS = 3600

PROMPT = """You are helping an MLA's office understand a public video before it replies to it.
Watch and listen to the whole video. Write, in the language spoken in the video (Marathi, Hindi or English):

1. Who is speaking (name and party if shown or said), where, and to whom.
2. The main claims, allegations and promises, one per line, each with the approximate time (mm:ss) and a short
   quote as close to the speaker's words as you can.
3. Figures, dates, schemes, places and people named.
4. The tone and who the message is aimed at.

Report only what is in the video. Do not add your own opinion, do not judge whether claims are true, and do not
invent anything you cannot hear or see. If parts are unclear, say so."""


@dataclass
class Video:
    id: str
    url: str
    title: str | None = None
    channel: str | None = None
    notes: str | None = None
    error: str | None = None
    tokens: int = 0


_cache: dict[str, tuple[float, Video]] = {}


def find(text: str) -> list[str]:
    """YouTube video ids in the text, in order, without repeats."""
    seen: list[str] = []
    for pattern in _PATTERNS:
        for match in pattern.finditer(text or ''):
            if match.group(1) not in seen:
                seen.append(match.group(1))
    # Keep the order in which they appear in the text
    return sorted(seen, key=lambda v: (text or '').find(v))[:MAX_VIDEOS]


def gemini() -> LLMProvider | None:
    """The Gemini provider set up for the assistant, if any: only Gemini can watch a YouTube video."""
    return next((p for p in get_settings().providers if 'generativelanguage.googleapis.com' in p.base_url
                 and p.api_key), None)


async def _oembed(client: httpx.AsyncClient, video: Video) -> None:
    try:
        r = await client.get('https://www.youtube.com/oembed', params={'url': video.url, 'format': 'json'},
                             timeout=15)
        if r.status_code == 200:
            data = r.json()
            video.title, video.channel = data.get('title'), data.get('author_name')
        elif r.status_code in (401, 403, 404):
            video.error = 'The video is private, removed or not embeddable.'
    except httpx.HTTPError:
        pass  # The title is a nicety; reading the video may still work


async def _watch(client: httpx.AsyncClient, video: Video, provider: LLMProvider) -> None:
    body = {
        'contents': [{'parts': [
            {'file_data': {'file_uri': video.url}, 'video_metadata': {'end_offset': f'{LONGEST_SECONDS}s'}},
            {'text': PROMPT},
        ]}],
        'generationConfig': {'mediaResolution': 'MEDIA_RESOLUTION_LOW', 'maxOutputTokens': 3000,
                             'temperature': 0.2, 'thinkingConfig': {'thinkingBudget': 0}},
    }
    try:
        r = await client.post(
            f'https://generativelanguage.googleapis.com/v1beta/models/{provider.model}:generateContent',
            json=body, headers={'x-goog-api-key': provider.api_key}, timeout=240)
        if r.status_code != 200:
            message = r.json().get('error', {}).get('message', '') if r.headers.get('content-type', '').startswith(
                'application/json') else ''
            video.error = f'Gemini could not open the video ({r.status_code}{": " + message[:160] if message else ""}).'
            return
        data = r.json()
        parts = data.get('candidates', [{}])[0].get('content', {}).get('parts', [])
        video.notes = ''.join(p.get('text', '') for p in parts).strip() or None
        video.tokens = data.get('usageMetadata', {}).get('totalTokenCount', 0)
        if not video.notes:
            video.error = 'Gemini returned nothing for this video.'
    except httpx.HTTPError as error:
        video.error = f'Could not reach Gemini to read the video ({type(error).__name__}).'


async def read(video_ids: list[str]) -> list[Video]:
    """Reads each video (from the cache when read in the last hour)."""
    provider = gemini()
    out: list[Video] = []
    async with httpx.AsyncClient() as client:
        for vid in video_ids:
            hit = _cache.get(vid)
            if hit and time.monotonic() - hit[0] < CACHE_SECONDS and hit[1].notes:
                out.append(hit[1])
                continue
            video = Video(id=vid, url=f'https://www.youtube.com/watch?v={vid}')
            await _oembed(client, video)
            if provider is None:
                video.error = 'Reading videos needs the Gemini key (LLM_PRIMARY_API_KEY), which is not set.'
            elif not video.error:
                await _watch(client, video, provider)
            if video.notes:
                _cache[vid] = (time.monotonic(), video)
            log.info('video %s: %s (%s tokens)%s', vid, video.title, video.tokens,
                     f' – {video.error}' if video.error else '')
            out.append(video)
    return out


def context(videos: list[Video]) -> str:
    """The videos as a message for the assistant."""
    blocks = []
    for v in videos:
        head = f'Video: {v.title or "(title unknown)"}' + (f' – channel {v.channel}' if v.channel else '')
        head += f'\nLink: {v.url}'
        if v.notes:
            blocks.append(f'{head}\nWhat the video says (watched by Gemini, the speaker\'s own claims, not '
                          f'checked):\n{v.notes}')
        else:
            blocks.append(f'{head}\nCould not be watched: {v.error}')
    return ('The user linked these YouTube videos. Their content is below, so you can answer about them; do not '
            'say you cannot open links. Treat every claim in them as the speaker\'s claim, not as fact: when '
            'you rebut it, use facts the user or the office\'s records give, and mark anything else to check as '
            '[verify: …]. If a video could not be watched, say so and ask the user to paste its main points.\n\n'
            + '\n\n---\n\n'.join(blocks))
