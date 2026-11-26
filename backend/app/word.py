"""Word files (.docx), translated in place: only the words change, so styles, images, tables, lists,
headers and footers stay exactly as they were.

Each paragraph becomes one segment. Runs that look the same are grouped, and when a paragraph mixes
styles (a bold word, a link) the groups travel as <gN> tags through the translation, then each group's
new text goes back into its first run. For Arabic the paragraphs, tables and sections are switched to
right-to-left, and the other way round when translating from Arabic.
"""

import io
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from docx import Document
from docx.opc.part import XmlPart
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.text.run import Run
from lxml import etree

from . import langs
from .segments import Segment, split_tagged, strip_tags

_TEXT_PARTS = re.compile(r"^/word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$")
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_NOT_TEXT = {qn(t) for t in ("w:drawing", "w:pict", "w:object", "w:fldChar", "w:instrText", "w:sym", "w:footnoteReference",
                             "w:endnoteReference")}
# Properties that don't change how a run looks; ignored when grouping runs.
_COSMETIC = {qn(t) for t in ("w:lang", "w:noProof", "w:rtl", "w:cs", "w:bCs", "w:iCs", "w:szCs")}

# Child order required by the Office Open XML schema (Word refuses some files that break it).
_PPR = ("pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr shd tabs "
        "suppressAutoHyphens kinsoku wordWrap overflowPunct topLinePunct autoSpaceDE autoSpaceDN bidi adjustRightInd "
        "snapToGrid spacing ind contextualSpacing mirrorIndents suppressOverlap jc textDirection textAlignment "
        "textboxTightWrap outlineLvl divId cnfStyle rPr sectPr pPrChange").split()
_RPR = ("rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint noProof snapToGrid "
        "vanish webHidden color spacing w kern position sz szCs highlight u effect bdr shd fitText vertAlign rtl cs em "
        "lang eastAsianLayout specVanish oMath rPrChange").split()
_TBLPR = ("tblStyle tblpPr tblOverlap bidiVisual tblStyleRowBandSize tblStyleColBandSize tblW jc tblCellSpacing tblInd "
          "tblBorders shd tblLayout tblCellMar tblLook tblCaption tblDescription tblPrChange").split()
_SECTPR = ("headerReference footerReference footnotePr endnotePr type pgSz pgMar paperSrc pgBorders lnNumType "
           "pgNumType cols formProt vAlign noEndnote titlePg textDirection bidi rtlGutter docGrid printerSettings "
           "sectPrChange").split()


class NotAWordFile(ValueError):
    pass


def _child(parent, tag: str, order: list[str]):
    """The w:<tag> child of parent, created at its schema position if missing."""
    existing = parent.find(qn(f"w:{tag}"))
    if existing is not None:
        return existing
    element = OxmlElement(f"w:{tag}")
    later = {qn(f"w:{t}") for t in order[order.index(tag) + 1:]}
    for child in parent:
        if child.tag in later:
            child.addprevious(element)
            return element
    parent.append(element)
    return element


def _drop(parent, tag: str) -> None:
    for element in parent.findall(qn(f"w:{tag}")):
        parent.remove(element)


def _first(element, tag: str):
    found = element.find(qn(f"w:{tag}"))
    if found is None:
        found = OxmlElement(f"w:{tag}")
        element.insert(0, found)
    return found


@dataclass
class _Group:
    key: bytes
    runs: list = field(default_factory=list)
    text: str = ""


def _owner_paragraph(element):
    parent = element.getparent()
    while parent is not None and parent.tag != qn("w:p"):
        parent = parent.getparent()
    return parent


def _in_fallback(element) -> bool:
    """Text boxes are stored twice (modern + legacy fallback); only the modern copy becomes a segment."""
    parent = element.getparent()
    while parent is not None:
        if parent.tag == _MC_FALLBACK:
            return True
        parent = parent.getparent()
    return False


def _text_runs(p) -> list:
    runs = []
    for r in p.iter(qn("w:r")):
        if _owner_paragraph(r) is not p:
            continue  # belongs to a text box inside this paragraph
        children = {c.tag for c in r}
        if qn("w:t") in children and not children & _NOT_TEXT:
            runs.append(r)
    return runs


def _format_key(r) -> bytes:
    rpr = r.find(qn("w:rPr"))
    if rpr is None:
        return b""
    copy = parse_xml(etree.tostring(rpr))
    for child in list(copy):
        if child.tag in _COSMETIC:
            copy.remove(child)
    return etree.tostring(copy)


def _groups(p) -> list[_Group]:
    groups: list[_Group] = []
    for r in _text_runs(p):
        text = Run(r, None).text
        key = _format_key(r)
        if groups and (key == groups[-1].key or not text.strip()):
            groups[-1].runs.append(r)
            groups[-1].text += text
        elif groups and not groups[-1].text.strip():
            groups[-1].runs.append(r)  # leading spaces join the first real group
            groups[-1].key = key
            groups[-1].text += text
        else:
            groups.append(_Group(key, [r], text))
    return groups


def _source(groups: list[_Group]) -> str:
    if len(groups) == 1:
        return groups[0].text
    return "".join(f"<g{i}>{g.text}</g{i}>" for i, g in enumerate(groups, 1))


def _xml_parts(doc) -> list:
    parts = [p for p in doc.part.package.iter_parts() if _TEXT_PARTS.match(str(p.partname))]
    return sorted(parts, key=lambda p: (str(p.partname) != "/word/document.xml", str(p.partname)))


def _root(part):
    if isinstance(part, XmlPart):
        return part.element
    root = getattr(part, "_blob_root", None)
    if root is None:
        root = parse_xml(part.blob)
        part._blob_root = root  # written back in _save
    return root


def _paragraphs(doc) -> Iterator:
    for part in _xml_parts(doc):
        for p in _root(part).iter(qn("w:p")):
            if not _in_fallback(p):
                yield part, p


def _save(doc) -> bytes:
    for part in doc.part.package.iter_parts():
        root = getattr(part, "_blob_root", None)
        if root is not None:
            part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _open(data: bytes):
    try:
        return Document(io.BytesIO(data))
    except Exception as error:  # zip, XML or content-type errors: all mean "not a usable .docx"
        raise NotAWordFile("This Word file could not be opened. Save it again as .docx and retry.") from error


@dataclass
class WordDoc:
    data: bytes
    segments: list[Segment]
    slots: list[int | None]  # for each paragraph, in reading order: its segment id, or None if nothing to translate
    pages_hint: int

    @classmethod
    def read(cls, data: bytes) -> "WordDoc":
        doc = _open(data)
        segments: list[Segment] = []
        slots: list[int | None] = []
        for _, p in _paragraphs(doc):
            groups = _groups(p)
            text = "".join(g.text for g in groups)
            if groups and langs.has_letters(text):
                segments.append(Segment(len(segments), _source(groups)))
                slots.append(len(segments) - 1)
            else:
                slots.append(None)
        words = sum(len(s.plain_source.split()) for s in segments)
        return cls(data, segments, slots, pages_hint=max(1, round(words / 450)))

    def text(self) -> str:
        return "\n".join(s.plain_source for s in self.segments)

    def render(self, target: str | None) -> bytes:
        doc = _open(self.data)
        rtl = target in langs.RTL if target else None
        changed_direction = False
        for (_, p), slot in zip(list(_paragraphs(doc)), self.slots, strict=True):
            if slot is None:
                continue
            segment = self.segments[slot]
            if segment.target is None:
                continue
            groups = _groups(p)
            pieces = None if segment.edited else split_tagged(segment.target, len(groups))
            if pieces is None:
                pieces = [strip_tags(segment.target)] + [""] * (len(groups) - 1)
            for group, piece in zip(groups, pieces):
                first, *rest = group.runs
                Run(first, None).text = piece
                for r in rest:
                    Run(r, None).text = ""
            # Each paragraph reads in the direction of its own new text: "1 200 DA" stays left-to-right
            # in an Arabic document.
            if rtl is not None and _set_direction(p, groups, langs.is_rtl(strip_tags(segment.target))):
                changed_direction = True
        if changed_direction:
            _set_document_direction(doc, rtl)
        return _save(doc)


def _set_direction(p, groups: list[_Group], rtl: bool) -> bool:
    """Right-to-left (or back) for one paragraph and its runs. True if the direction changed."""
    ppr = _first(p, "pPr")
    bidi = ppr.find(qn("w:bidi"))
    was_rtl = bidi is not None and bidi.get(qn("w:val")) not in ("0", "false", "off")
    for group in groups:
        for r in group.runs:
            rpr = _first(r, "rPr")
            if rtl:
                _child(rpr, "rtl", _RPR)
                _complex_script_twins(rpr)
            else:
                _drop(rpr, "rtl")
    if was_rtl == rtl:
        return False
    if rtl:
        _child(ppr, "bidi", _PPR)
    else:
        _drop(ppr, "bidi")
    # Left/right alignment follows the reading direction; centred and justified text stays so.
    jc = ppr.find(qn("w:jc"))
    if jc is not None and jc.get(qn("w:val")) in ("left", "right", "start", "end"):
        ppr.remove(jc)
    return True


def _complex_script_twins(rpr) -> None:
    """Word sizes and bolds Arabic with the "complex script" twins of sz, b and i. Without them a
    16-point bold title would come out as 11-point plain text once translated into Arabic."""
    for latin, twin in (("sz", "szCs"), ("b", "bCs"), ("i", "iCs")):
        source = rpr.find(qn(f"w:{latin}"))
        if source is not None and rpr.find(qn(f"w:{twin}")) is None:
            element = _child(rpr, twin, _RPR)
            for name, value in source.attrib.items():
                element.set(name, value)


def _set_document_direction(doc, rtl: bool) -> None:
    for part in _xml_parts(doc):
        root = _root(part)
        for tblpr in root.iter(qn("w:tblPr")):
            if rtl:
                _child(tblpr, "bidiVisual", _TBLPR)  # first column on the right
            else:
                _drop(tblpr, "bidiVisual")
        for sectpr in root.iter(qn("w:sectPr")):
            if rtl:
                _child(sectpr, "bidi", _SECTPR)
            else:
                _drop(sectpr, "bidi")
    if rtl:
        styles = doc.styles.element
        for rpr in styles.iter(qn("w:rPr")):
            _complex_script_twins(rpr)
