"""
Remove citizen data from text before it is sent to an outside AI provider.

Removed: Indian mobile numbers (with +91, 0, spaces or Marathi digits), Aadhaar
numbers, PAN numbers, e-mail addresses, and the names of citizens who have
complaints on record. Each is replaced by a label such as [mobile removed], so
the model still understands the sentence.

This is a safety net, not a guarantee: a name spelled differently from the
complaint record, or a detail such as a house address, can still get through.
Staff should not paste citizen details into the assistant.
"""

import re
import time
from collections import Counter

from app.core.db import query

_DEVANAGARI = str.maketrans('०१२३४५६७८९', '0123456789')
_D = r'[0-9०-९]'
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ('e-mail', re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')),
    ('Aadhaar number', re.compile(rf'(?<!{_D})[2-9२-९]{_D}{{3}}[\s-]?{_D}{{4}}[\s-]?{_D}{{4}}(?!{_D})')),
    ('mobile number', re.compile(rf'(?<!{_D})(?:(?:\+|00)?(?:91|९१)[\s-]?|[0०])?[6-9६-९]{_D}{{4}}[\s-]?{_D}{{5}}(?!{_D})')),
    ('PAN', re.compile(r'\b[A-Z]{5}[0-9]{4}[A-Z]\b')),
]

_names: list[str] = []
_names_loaded = 0.0
_NAMES_TTL = 300


def _citizen_names() -> list[str]:
    """Distinct citizen names from complaints, longest first (refreshed every 5 minutes)."""
    global _names, _names_loaded
    if time.monotonic() - _names_loaded > _NAMES_TTL:
        rows = query("""SELECT DISTINCT LTRIM(RTRIM(citizen_name)) AS n FROM dbo.complaint
                        WHERE citizen_name IS NOT NULL AND LEN(LTRIM(RTRIM(citizen_name))) >= 5""")
        _names = sorted({r['n'] for r in rows}, key=len, reverse=True)
        _names_loaded = time.monotonic()
    return _names


def redact(text: str) -> tuple[str, Counter]:
    """Text with citizen data replaced, and how many of each kind were removed."""
    found: Counter = Counter()
    for label, pattern in _PATTERNS:
        def replace(match: re.Match[str], label: str = label) -> str:
            found[label] += 1
            return f'[{label} removed]'

        text = pattern.sub(replace, text)
    for name in _citizen_names():
        pattern = re.compile(re.escape(name), re.IGNORECASE)
        text, count = pattern.subn('[citizen name removed]', text)
        if count:
            found['citizen name'] += count
    return text, found


def describe(found: Counter) -> list[str]:
    """['2 mobile numbers', '1 citizen name']"""
    out = []
    for label, count in found.most_common():
        noun = label if count == 1 else (label + 's' if not label.endswith('s') else label)
        out.append(f'{count} {noun}')
    return out
