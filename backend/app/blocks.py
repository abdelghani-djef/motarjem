"""Documents rebuilt from PDFs and photos: a list of blocks (headings, paragraphs, list items, tables),
written out as a clean Word file. Each block's text is a segment, so it can be translated and reviewed
like a Word paragraph."""

import io
from dataclasses import dataclass, field

from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml.ns import qn
from docx.shared import Pt

from . import langs
from .segments import Segment
from .word import _PPR, _RPR, _SECTPR, _TBLPR, _child, _complex_script_twins, _first

KINDS = ("heading", "paragraph", "list_item", "table")

# What the AI returns for one page (strict structured output: every field is always present).
PAGE_SCHEMA = {
    "name": "page",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["blocks"],
        "properties": {
            "blocks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["type", "level", "ordered", "text", "rows"],
                    "properties": {
                        "type": {"type": "string", "enum": list(KINDS)},
                        "level": {"type": "integer"},
                        "ordered": {"type": "boolean"},
                        "text": {"type": "string"},
                        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                    },
                },
            }
        },
    },
}

LAYOUT_RULES = """Block types:
- heading: level 1 for the document title, 2 for a section, 3 for a sub-section.
- paragraph: one whole paragraph. Join the lines that belong to it and undo words split by a hyphen at a line end.
- list_item: one bullet or numbered point; level 0, or 1-2 when nested; ordered = true for numbered or lettered
  lists. Leave the bullet, number or letter out of the text.
- table: rows of cell texts (the header row first, if any), every row with the same number of cells.
Unused fields: text "", rows [], level 0, ordered false.
Skip page numbers, repeated running headers and footers, stamps and signatures."""


@dataclass
class Block:
    kind: str  # heading, paragraph, list_item, table, page_break
    level: int = 0
    ordered: bool = False
    segment: int | None = None
    cells: list[list[int | None]] = field(default_factory=list)


@dataclass
class BlockDoc:
    blocks: list[Block] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)

    def _segment(self, text: str) -> int | None:
        text = " ".join(text.split()) if "\n" not in text else text.strip()
        if not text:
            return None
        self.segments.append(Segment(len(self.segments), text))
        return len(self.segments) - 1

    def add_page(self, raw_blocks: list[dict]) -> None:
        """Adds one page of blocks as returned by the AI, after a page break if it isn't the first page."""
        if self.blocks:
            self.blocks.append(Block("page_break"))
        for raw in raw_blocks:
            kind = raw.get("type")
            if kind == "table":
                rows = [[str(c) for c in row] for row in raw.get("rows") or [] if isinstance(row, list)]
                rows = [row for row in rows if any(c.strip() for c in row)]
                if rows:
                    width = max(len(row) for row in rows)
                    self.blocks.append(Block("table", cells=[
                        [self._segment(c) for c in row + [""] * (width - len(row))] for row in rows]))
            elif kind in KINDS:
                segment = self._segment(str(raw.get("text") or ""))
                if segment is not None:
                    level = int(raw.get("level") or 0)
                    level = min(max(level, 1), 3) if kind == "heading" else min(max(level, 0), 2)
                    self.blocks.append(Block(kind, level=level, ordered=bool(raw.get("ordered")), segment=segment))

    def add_plain_page(self, text: str) -> None:
        """A page read without the AI: paragraphs separated by blank lines."""
        paragraphs = [" ".join(p.split()) for p in text.split("\n\n")]
        self.add_page([{"type": "paragraph", "text": p} for p in paragraphs if p])

    def text(self) -> str:
        return "\n".join(s.source for s in self.segments)

    def render(self, target: str | None, source_lang: str | None) -> bytes:
        language = target or source_lang or "en"
        rtl_document = language in langs.RTL
        doc = Document()
        _base_style(doc)

        def text_of(index: int | None) -> str:
            if index is None:
                return ""
            segment = self.segments[index]
            return segment.target if segment.target is not None else segment.source

        for block in self.blocks:
            if block.kind == "page_break":
                doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
            elif block.kind == "table":
                columns = len(block.cells[0])
                table = doc.add_table(rows=len(block.cells), cols=columns)
                table.style = "Table Grid"
                if rtl_document:
                    _child(_first(table._tbl, "tblPr"), "bidiVisual", _TBLPR)
                for r, row in enumerate(block.cells):
                    for c, index in enumerate(row):
                        cell = table.cell(r, c)
                        cell.text = text_of(index)
                        for paragraph in cell.paragraphs:
                            _direction(paragraph, cell.text, rtl_document)
                            if r == 0 and len(block.cells) > 1:
                                for run in paragraph.runs:
                                    run.bold = True
                                    _complex_script_twins(_first(run._r, "rPr"))
                doc.add_paragraph()
            else:
                text = text_of(block.segment)
                if block.kind == "heading":
                    paragraph = doc.add_heading(text, level=block.level)
                elif block.kind == "list_item":
                    style = "List Number" if block.ordered else "List Bullet"
                    paragraph = doc.add_paragraph(text, style=style + (f" {block.level + 1}" if block.level else ""))
                else:
                    paragraph = doc.add_paragraph(text)
                _direction(paragraph, text, rtl_document)

        if rtl_document:
            for sectpr in doc.element.body.iter(qn("w:sectPr")):
                _child(sectpr, "bidi", _SECTPR)
            for rpr in doc.styles.element.iter(qn("w:rPr")):
                _complex_script_twins(rpr)
        out = io.BytesIO()
        doc.save(out)
        return out.getvalue()


def _base_style(doc) -> None:
    """Arial for every script (it has Arabic letters on Windows and Mac), 11 pt."""
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(11)
    fonts = _child(normal.element.get_or_add_rPr(), "rFonts", _RPR)
    for attribute in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(attribute), "Arial")
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        rpr = doc.styles[name].element.get_or_add_rPr()
        fonts = _child(rpr, "rFonts", _RPR)
        for attribute in ("w:ascii", "w:hAnsi", "w:cs"):
            fonts.set(qn(attribute), "Arial")
        for theme in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
            fonts.attrib.pop(qn(theme), None)


def _direction(paragraph, text: str, rtl_document: bool) -> None:
    """Each paragraph reads in the direction of its own first letter (a French line can sit in an Arabic page)."""
    rtl = langs.is_rtl(text) if text.strip() else rtl_document
    if not rtl:
        return
    _child(_first(paragraph._p, "pPr"), "bidi", _PPR)
    for run in paragraph.runs:
        rpr = _first(run._r, "rPr")
        _child(rpr, "rtl", _RPR)
        _complex_script_twins(rpr)
