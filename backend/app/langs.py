"""The three languages, and a quick guess of a text's language (no AI needed for that)."""

import re

NAMES = {"ar": "Arabic", "fr": "French", "en": "English"}
RTL = {"ar"}

_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_LATIN = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿŒœ]")
_WORDS = re.compile(r"[a-zà-öø-ÿœ']+")
_FR = set("le la les un une des du de et est sont pour dans sur avec par pas que qui ce cette ces au aux vous nous "
          "être avoir fait plus mais ou où leur votre notre très sans entre".split())
_EN = set("the a an and is are for in on with by not that which this these to of you we be have has more but or "
          "their your our very without between from will would".split())


def detect(text: str) -> str | None:
    """'ar', 'fr' or 'en' for the main language of the text; None if there's too little text to tell."""
    sample = text[:30000]
    arabic = len(_ARABIC.findall(sample))
    latin = len(_LATIN.findall(sample))
    if arabic + latin < 12:
        return None
    if arabic > latin:
        return "ar"
    words = _WORDS.findall(sample.lower())
    french = sum(w in _FR for w in words) + 3 * len(re.findall(r"[éèêàçùœ]", sample.lower()))
    english = sum(w in _EN for w in words)
    return "fr" if french >= english else "en"


def is_rtl(text: str) -> bool:
    """True when the first letter of the text is Arabic."""
    for char in text:
        if _ARABIC.match(char):
            return True
        if _LATIN.match(char):
            return False
    return False


def has_letters(text: str) -> bool:
    return bool(_ARABIC.search(text) or _LATIN.search(text))
