"""
Which language a complaint is written in: MR, HI or EN (dbo.language codes).

- Devanagari text: Marathi or Hindi, from words and endings only one of them uses (आहे / है, आणि / और, ळ …).
- Latin letters: English, or Marathi / Hindi typed in English letters ("gavat pani nahi ahe"). Those are tagged
  MR / HI with romanized = True, so the office can tell them apart from English.

Ties go to Marathi, the language of the constituency. Short or unclear text falls back the same way.
"""

import re
from dataclasses import dataclass

_DEVANAGARI = re.compile(r'[ऀ-ॿ]')
_LATIN = re.compile(r'[A-Za-z]')
_WORD = re.compile(r'[ऀ-ॿ]+|[A-Za-z]+')

_MR = {'आहे', 'आहेत', 'नाही', 'नाहीत', 'आणि', 'मध्ये', 'साठी', 'झाला', 'झाली', 'झाले', 'होते', 'होती', 'आम्ही',
       'आम्हाला', 'आमच्या', 'आमचे', 'आमची', 'येथे', 'इथे', 'तिथे', 'करावे', 'करावी', 'करावा', 'करणे', 'पाहिजे',
       'गावात', 'गावातील', 'केली', 'केले', 'केला', 'पण', 'खूप', 'लवकर', 'त्यामुळे', 'कृपया', 'नये', 'असून',
       'व', 'हे', 'ही', 'तो', 'ती', 'ते', 'मिळाला', 'मिळाली', 'मिळत', 'पाणी', 'रस्ता', 'शेतकरी', 'दिवसांपासून'}
_HI = {'है', 'हैं', 'नहीं', 'और', 'में', 'का', 'की', 'के', 'को', 'से', 'था', 'थी', 'थे', 'गया', 'गयी', 'गई',
       'किया', 'हमारे', 'हमारा', 'हमें', 'यह', 'वह', 'लिए', 'रहा', 'रही', 'बहुत', 'पर', 'भी', 'जल्दी', 'गांव',
       'गाँव', 'सड़क', 'पानी', 'कोई', 'कुछ', 'दिया', 'मिला', 'मिली', 'होता', 'होती', 'दिनों'}
# Marathi endings stuck to the word (गावाच्या, शाळेला, रस्त्यावर)
_MR_ENDINGS = ('च्या', 'ाचा', 'ाची', 'ाचे', 'ेला', 'ाला', 'ावर', 'ामध्ये', 'ातील', 'ळे', 'ळा', 'ळी')

_MR_LATIN = {'ahe', 'aahe', 'ahet', 'aahet', 'nahi', 'nahee', 'naahi', 'nahit', 'ani', 'aani', 'madhe', 'madhye',
             'sathi', 'saathi', 'zala', 'zali', 'zale', 'jhala', 'jhali', 'hote', 'hoti', 'amhi', 'aamhi', 'amhala',
             'aamhala', 'amchya', 'aamchya', 'amcha', 'amchi', 'amche', 'ithe', 'yethe', 'tithe', 'karave', 'karavi',
             'karava', 'karne', 'pahije', 'gavat', 'gaavat', 'gavatil', 'keli', 'kela', 'khup', 'lavkar', 'lavkarat',
             'tyamule', 'krupaya', 'naye', 'pani', 'paani', 'rasta', 'raste', 'rastyavar', 'khadde', 'vij', 'veej',
             'divas', 'divasapasun', 'milala', 'milali', 'milat', 'shetkari', 'shala', 'gaon', 'gav', 'gaav', 'kahi',
             'kay', 'kadhi', 'band', 'chalu', 'tar', 'pan', 'aahot', 'ahot', 'dya', 'dyave', 'mhanun'}
_HI_LATIN = {'hai', 'hain', 'nahin', 'mein', 'aur', 'hamare', 'hamara', 'hamari', 'hume', 'humein', 'kya', 'gaya',
             'gayi', 'karo', 'kijiye', 'kripya', 'sadak', 'bahut', 'yeh', 'woh', 'liye', 'raha', 'rahi', 'kuch',
             'koi', 'diya', 'mila', 'mili', 'hota', 'hoti', 'dinon', 'gaon', 'paani', 'jaldi', 'ki', 'ka', 'ke',
             'ko', 'se', 'tha', 'thi', 'bhi', 'par'}
ENGLISH_WORDS = {'the', 'is', 'are', 'was', 'were', 'and', 'of', 'in', 'to', 'not', 'for', 'has', 'have', 'been', 'no',
       'please', 'since', 'from', 'with', 'our', 'we', 'my', 'road', 'water', 'supply', 'village', 'broken',
       'repair', 'days', 'months', 'there', 'this', 'that', 'it', 'on', 'at', 'by', 'be', 'near', 'needs',
       'pending', 'application', 'received', 'yet', 'still', 'issue', 'problem', 'complaint', 'request'}


@dataclass
class Language:
    code: str           # MR | HI | EN
    romanized: bool     # Marathi / Hindi typed in English letters

    @property
    def label(self) -> str:
        name = {'MR': 'Marathi', 'HI': 'Hindi', 'EN': 'English'}[self.code]
        return f'{name} in English letters' if self.romanized else name


def detect_language(text: str | None) -> Language:
    text = text or ''
    deva, latin = len(_DEVANAGARI.findall(text)), len(_LATIN.findall(text))
    words = _WORD.findall(text)
    if deva >= latin and deva:
        mr = 2 * text.count('ळ')
        hi = 0
        for w in words:
            mr += (w in _MR) + any(w.endswith(e) and len(w) > len(e) + 1 for e in _MR_ENDINGS)
            hi += w in _HI
        return Language('HI' if hi > mr else 'MR', False)
    if not latin:
        return Language('MR', False)
    lower = [w.lower() for w in words if _LATIN.match(w)]
    mr = sum(w in _MR_LATIN for w in lower)
    hi = sum(w in _HI_LATIN for w in lower)
    en = sum(w in ENGLISH_WORDS for w in lower)
    if max(mr, hi) == 0 or en > max(mr, hi):
        return Language('EN', False)
    return Language('HI' if hi > mr else 'MR', True)
