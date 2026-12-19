"""
Legacy (non-Unicode) Devanagari fonts in office registers.

Many Marathi registers were typed in Kruti Dev (or DevLys, which uses the same keyboard): the file holds plain
Latin letters ("fdlku") that only look Marathi with the font applied. Once the font is gone (CSV, another PC)
the text is unreadable, so it is converted to Unicode (किसान) before cleaning.

- kruti_to_unicode(text): Kruti Dev 010 / DevLys 010 → Unicode Devanagari.
- font_kind(font name): 'krutidev', 'shreelipi' or None, from an Excel cell's font.
- looks_like_krutidev(values): a guess for CSV columns, where the font is lost.

Shree-Lipi is detected (from the Excel font) but not converted: each Shree-Lipi font has its own layout, so the
conversion needs a sample file from the office.
"""

import re
import unicodedata

from app.services.language import ENGLISH_WORDS

PRE_I = '\x01'  # Kruti 'f' (ि is typed before the consonant)
REPH = '\x02'   # Kruti 'Z' (र् is typed after the syllable it sits on)

# Longest match first. Visual order: a half letter followed by 'k' (the ा bar) is the full letter.
_MAP = {
    # independent vowels
    'v‚': 'ऑ', 'vks': 'ओ', 'vkS': 'औ', 'vk': 'आ', 'v': 'अ', 'b±': 'ईं', 'bZ': 'ई', 'Ã': 'ई', 'b': 'इ',
    'm': 'उ', 'Å': 'ऊ', '_': 'ऋ', ',s': 'ऐ', ',': 'ए',
    # conjuncts and special forms
    '{k': 'क्ष', '{': 'क्ष्', '=': 'त्र', '«': 'त्र्', 'K': 'ज्ञ', 'J': 'श्र', 'Ùk': 'त्त', 'Ù': 'त्त्',
    'Dr': 'क्त', 'Ø': 'क्र', 'Ý': 'फ्र', 'æ': 'द्र', 'ç': 'प्र', 'Á': 'प्र', 'xz': 'ग्र', '#': 'रु', ':': 'रू',
    'à': 'ह्न', 'á': 'ह्य', 'â': 'हृ', 'ã': 'ह्म', 'ºz': 'ह्र', 'º': 'ह्', 'í': 'द्द', 'ì': 'ड्ड', 'ê': 'ट्ट',
    'ë': 'ट्ठ', 'ï': 'ड्ढ', '|': 'द्य', '}': 'द्व', ')': 'द्ध', 'ô': 'क्क', '–': 'दृ', '—': 'कृ',
    'é': 'न्न', '™': 'न्न्', 'z': '्र', 'ª': '्र', 'î': '्य',
    # consonants: full, half, half + ा bar
    'd': 'क', 'D': 'क्', 'Dk': 'क', '[k': 'ख', '[': 'ख्', 'x': 'ग', 'X': 'ग्', 'Xk': 'ग', '?k': 'घ', '?': 'घ्',
    '³': 'ङ', 'p': 'च', 'P': 'च्', 'Pk': 'च', 'N': 'छ', 't': 'ज', 'T': 'ज्', 'Tk': 'ज', '>': 'झ', '÷': 'झ्',
    '¥': 'ञ', 'V': 'ट', 'B': 'ठ', 'M': 'ड', '<': 'ढ', '.k': 'ण', '.': 'ण्', 'r': 'त', 'R': 'त्', 'Rk': 'त',
    'Fk': 'थ', 'F': 'थ्', 'n': 'द', '/k': 'ध', '/': 'ध्', 'èk': 'ध', 'è': 'ध्', 'u': 'न', 'U': 'न्', 'Uk': 'न',
    'i': 'प', 'I': 'प्', 'Ik': 'प', 'Q': 'फ', '¶': 'फ्', 'c': 'ब', 'C': 'ब्', 'Ck': 'ब', 'Hk': 'भ', 'H': 'भ्',
    'e': 'म', 'E': 'म्', 'Ek': 'म', ';': 'य', '¸': 'य्', 'j': 'र', 'y': 'ल', 'Y': 'ल्', 'Yk': 'ल', 'G': 'ळ',
    'o': 'व', 'O': 'व्', 'Ok': 'व', "'k": 'श', "'": 'श्', '"k': 'ष', '"': 'ष्', 'l': 'स', 'L': 'स्', 'Lk': 'स',
    'g': 'ह',
    # vowel signs and marks
    'ks': 'ो', 'kS': 'ौ', 'k': 'ा', 'h': 'ी', 'q': 'ु', 'w': 'ू', '`': 'ृ', 's': 'े', 'S': 'ै', '‚': 'ॉ',
    'a': 'ं', '¡': 'ँ', '%': 'ः', 'W': 'ॅ', '~': '्', '+': '़', 'f': PRE_I, 'Z': REPH, '±': REPH + 'ं',
    'Ê': 'ी' + REPH,
    # punctuation the font moves around
    'A': '।', '-': '.', '&': '-', ']': ',', '@': '/', '\\': '?', '^': '‘', '*': '’', 'Þ': '“', 'ß': '”',
    '¼': '(', '½': ')', '¿': '{', 'À': '}', '¾': '=', '(': ';', '$': '+', '•': 'ऽ', '·': 'ऽ', 'ñ': '॰',
    # Kruti's own digits (plain 0-9 stay as they are)
    'å': '0', 'ƒ': '1', '„': '2', '…': '3', '†': '4', '‡': '5', 'ˆ': '6', '‰': '7', 'Š': '8', '‹': '9',
}
_LONGEST = max(map(len, _MAP))

_CONSONANT = re.compile('[क-हक़-य़]')  # क-ह (ळ included), क़-य़
_SIGNS = set('ािीुूृॄेैोौॉॅंँः़')


def _is_consonant(ch: str) -> bool:
    return bool(_CONSONANT.fullmatch(ch))


def _cluster_end(chars: list[str], i: int) -> int:
    """Index just past the consonant cluster starting at i (क, क़, क्ष, स्थ, क्र …)."""
    j = i
    while j < len(chars) and _is_consonant(chars[j]):
        j += 1
        if j < len(chars) and chars[j] == '़':
            j += 1
        if j + 1 < len(chars) and chars[j] == '्' and _is_consonant(chars[j + 1]):
            j += 1
            continue
        break
    return j


def _cluster_start(chars: list[str], end: int) -> int:
    """Index of the first letter of the consonant cluster ending just before `end`, skipping vowel signs."""
    i = end
    while i > 0 and chars[i - 1] in _SIGNS:
        i -= 1
    if i > 0 and _is_consonant(chars[i - 1]):
        i -= 1
        while i >= 2 and chars[i - 1] == '्' and _is_consonant(chars[i - 2]):
            i -= 2
    return i


def kruti_to_unicode(text: str | None) -> str:
    if not text:
        return text or ''
    # Typing repeats that render the same
    text = str(text).replace('aa', 'a').replace('ZZ', 'Z')
    out: list[str] = []
    i = 0
    while i < len(text):
        for size in range(min(_LONGEST, len(text) - i), 0, -1):
            piece = text[i:i + size]
            if piece in _MAP:
                out.extend(_MAP[piece])
                i += size
                break
        else:
            out.append(text[i])
            i += 1

    # ि: typed before the consonant cluster, stored after it
    chars, k = out, 0
    while k < len(chars):
        if chars[k] == PRE_I:
            end = _cluster_end(chars, k + 1)
            if end > k + 1:
                chars[k:end] = chars[k + 1:end] + ['ि']
                k = end
                continue
            chars[k] = 'ि'
        k += 1

    # र्: typed after the syllable, stored before its consonant cluster
    k = 0
    while k < len(chars):
        if chars[k] == REPH:
            start = _cluster_start(chars, k)
            del chars[k]
            chars[start:start] = ['र', '्']
            k += 2
        k += 1

    # The ा bar with the candra on top (vkW, dkW) is ऑ / ॉ
    result = ''.join(chars).replace('आॅ', 'ऑ').replace('ाॅ', 'ॉ')
    return unicodedata.normalize('NFC', result)


# ------------------------------------------------------------------ detection

def font_kind(font_name: str | None) -> str | None:
    """Which legacy layout an Excel font uses, from its name."""
    name = (font_name or '').lower().replace(' ', '').replace('-', '')
    if 'kruti' in name or 'devlys' in name:
        return 'krutidev'
    if 'shree' in name:
        return 'shreelipi'
    return None


_DEVANAGARI = re.compile(r'[ऀ-ॿ]')
_KRUTI_WORD = re.compile(
    r"[a-z][A-Z]"                       # capital in the middle of a word (LoPNrk = स्वच्छता)
    r"|[a-zA-Z][.;'\"\[\]{|~`/][a-zA-Z]"  # Kruti letters on punctuation keys inside a word (ik.kh, js'ku)
    r"|^[\['\"{/][a-zA-Z]"              # … or starting it ([kjkc = खराब)
    r"|[a-zA-Z][;\]]"                   # य / , after a letter (dk;Z, ukgh])
    r"|[a-zA-Z]Z\b"                     # reph at the end of a syllable (dkMZ = कार्ड)
    r"|\bf[a-zA-Z]"                     # ि typed before the consonant (fdlku = किसान)
    r"|[a-zA-Z]k\b"                     # word ending in the ा bar (jLrk = रस्ता)
)


def looks_like_krutidev(values: list) -> bool:
    """True when a column's text reads like Kruti Dev typed without its font (a guess for CSV files)."""
    words, hits, english, letters, ks = 0, 0, 0, 0, 0
    for v in values:
        if not isinstance(v, str) or _DEVANAGARI.search(v):
            continue
        for w in v.split():
            if not re.search(r'[A-Za-z]', w):
                continue
            words += 1
            if _KRUTI_WORD.search(w):
                hits += 1
            english += w.lower().strip('.,;:!?') in ENGLISH_WORDS
            letters += sum(c.isalpha() for c in w)
            ks += w.count('k')
    # The ा bar makes 'k' about one letter in eight; English and Marathi typed in English letters stay far below.
    # Everyday English words (the, is, to …) almost never come out of Kruti Dev typing.
    return (words >= 3 and hits / words >= 0.35 and english / words < 0.15
            and letters > 0 and ks / letters >= 0.07)
