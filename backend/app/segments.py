"""A document as a list of text segments to translate and review.

Word files keep their inline formatting through tags: a paragraph with a bold word becomes
"Press <g2>Save</g2> to finish", and the translation must give the tags back in the same order.
"""

import re
from dataclasses import dataclass

TAG = re.compile(r"</?g(\d+)>")
_PIECE = re.compile(r"<g(\d+)>(.*?)</g\1>", re.DOTALL)


@dataclass
class Segment:
    id: int
    source: str          # may contain <gN> tags
    target: str | None = None
    edited: bool = False  # changed by hand in the review screen
    failed: bool = False  # the AI could not translate it; the original text is kept

    @property
    def plain_source(self) -> str:
        return strip_tags(self.source)

    @property
    def plain_target(self) -> str | None:
        return None if self.target is None else strip_tags(self.target)


def strip_tags(text: str) -> str:
    return TAG.sub("", text)


def tag_ids(text: str) -> list[int]:
    return [int(m[1]) for m in TAG.finditer(text) if not m[0].startswith("</")]


def split_tagged(text: str, groups: int) -> list[str] | None:
    """The text of each group from a tagged translation, or None if the tags didn't come back intact.
    Text outside the tags is kept with the group before it (or the first group)."""
    if groups == 1:
        return [strip_tags(text)]
    pieces = [""] * groups
    expected = list(range(1, groups + 1))
    found = []
    position = 0
    last = 0
    for match in _PIECE.finditer(text):
        number = int(match[1])
        if not 1 <= number <= groups:
            return None
        outside = text[position:match.start()]
        if outside:
            pieces[last] += strip_tags(outside)
        pieces[number - 1] += strip_tags(match[2])
        found.append(number)
        last = number - 1
        position = match.end()
    tail = text[position:]
    if tail:
        pieces[last] += strip_tags(tail)
    return pieces if found == expected else None
