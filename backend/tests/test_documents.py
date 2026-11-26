"""Word round trips, rebuilt documents, tags, glossary and language detection. No network."""

import io

from docx import Document

from app import langs
from app.blocks import BlockDoc
from app.files import clean_text
from app.reader import heuristic_paragraphs
from app.segments import split_tagged
from app.translate import _batches, parse_glossary
from app.word import WordDoc


def word_file() -> bytes:
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Rapport mensuel"
    doc.add_heading("Guide d'utilisation", 1)
    p = doc.add_paragraph("Appuyez sur ")
    p.add_run("Enregistrer").bold = True
    p.add_run(" pour terminer.")
    doc.add_paragraph("2024")  # no letters: not translated
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Prix"
    table.cell(0, 1).text = "1 200 DA"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def test_word_segments_keep_inline_formatting_as_tags():
    doc = WordDoc.read(word_file())
    sources = [s.source for s in doc.segments]
    assert "<g1>Appuyez sur </g1><g2>Enregistrer</g2><g3> pour terminer.</g3>" in sources
    assert "Rapport mensuel" in sources  # headers are translated too
    assert "2024" not in sources


def test_word_render_into_arabic_switches_direction_and_keeps_bold():
    doc = WordDoc.read(word_file())
    arabic = {
        "Guide d'utilisation": "دليل الاستخدام",
        "<g1>Appuyez sur </g1><g2>Enregistrer</g2><g3> pour terminer.</g3>": "<g1>اضغط على </g1><g2>حفظ</g2><g3> للإنهاء.</g3>",
        "Prix": "السعر", "1 200 DA": "1 200 DA", "Rapport mensuel": "تقرير شهري",
    }
    for segment in doc.segments:
        segment.target = arabic[segment.source]
    result = Document(io.BytesIO(doc.render("ar")))
    paragraph = result.paragraphs[1]
    assert [(r.text, r.bold) for r in paragraph.runs] == [("اضغط على ", None), ("حفظ", True), (" للإنهاء.", None)]
    assert "<w:bidi/>" in paragraph._p.xml
    assert result.sections[0].header.paragraphs[0].text == "تقرير شهري"
    assert "bidiVisual" in result.tables[0]._tbl.xml
    price = result.tables[0].cell(0, 1).paragraphs[0]
    assert "<w:bidi/>" not in price._p.xml  # no Arabic letters: stays left-to-right
    assert result.paragraphs[2].text == "2024"


def test_word_render_with_broken_tags_keeps_the_text():
    doc = WordDoc.read(word_file())
    for segment in doc.segments:
        segment.target = segment.source.replace("<g2>", "").replace("</g2>", "") + " !"
    result = Document(io.BytesIO(doc.render("en")))
    assert result.paragraphs[1].text == "Appuyez sur Enregistrer pour terminer. !"


def test_edited_segment_goes_into_the_first_group():
    doc = WordDoc.read(word_file())
    segment = next(s for s in doc.segments if s.source.startswith("<g1>"))
    segment.target, segment.edited = "Click Save to finish.", True
    result = Document(io.BytesIO(doc.render("en")))
    assert result.paragraphs[1].text == "Click Save to finish."


def test_split_tagged():
    assert split_tagged("<g1>a </g1><g2>b</g2>", 2) == ["a ", "b"]
    assert split_tagged("x <g1>a</g1> y <g2>b</g2> z", 2) == ["x a y ", "b z"]
    assert split_tagged("<g2>b</g2><g1>a</g1>", 2) is None  # order changed
    assert split_tagged("<g1>a</g1>", 2) is None  # tag missing
    assert split_tagged("<g1>plain</g1>", 1) == ["plain"]


def test_block_doc_builds_headings_lists_tables_and_pages():
    doc = BlockDoc()
    doc.add_page([
        {"type": "heading", "level": 1, "ordered": False, "text": "Titre", "rows": []},
        {"type": "list_item", "level": 0, "ordered": True, "text": "Premier point", "rows": []},
        {"type": "table", "level": 0, "ordered": False, "text": "", "rows": [["A", "B"], ["1"]]},
    ])
    doc.add_plain_page("Second paragraphe\nsur deux lignes.\n\nTroisième.")
    assert [b.kind for b in doc.blocks] == ["heading", "list_item", "table", "page_break", "paragraph", "paragraph"]
    assert doc.segments[-2].source == "Second paragraphe sur deux lignes."
    table = next(b for b in doc.blocks if b.kind == "table")
    assert len(table.cells[1]) == 2 and table.cells[1][1] is None  # short rows are padded
    result = Document(io.BytesIO(doc.render(None, "fr")))
    assert result.paragraphs[0].style.name == "Heading 1"
    assert result.paragraphs[1].style.name == "List Number"


def test_block_doc_in_arabic_is_right_to_left():
    doc = BlockDoc()
    doc.add_page([{"type": "paragraph", "level": 0, "ordered": False, "text": "مرحبا بكم", "rows": []}])
    xml = Document(io.BytesIO(doc.render(None, "ar"))).paragraphs[0]._p.xml
    assert "<w:bidi/>" in xml and "<w:rtl/>" in xml


def test_language_detection():
    assert langs.detect("Ceci est une phrase en français pour le test.") == "fr"
    assert langs.detect("This is an English sentence for the test.") == "en"
    assert langs.detect("هذه جملة باللغة العربية للاختبار") == "ar"
    assert langs.detect("12 34") is None
    assert langs.is_rtl("1. التثبيت") and not langs.is_rtl("1 200 DA")


def test_glossary_lines():
    assert parse_glossary("devis = quotation\nfacture -> invoice\n\nbad line\nTVA\tVAT") == [
        ("devis", "quotation"), ("facture", "invoice"), ("TVA", "VAT")]


def test_batches_respect_the_size_limit():
    texts = ["mot " * 300] * 5
    batches = _batches(texts)
    assert len(batches) > 1 and sum(len(b.texts) for b in batches) == 5


def test_pdf_text_helpers():
    assert clean_text("ﺳﻼﻡ") == "سلام"  # presentation forms back to letters
    lines = ("Une ligne assez longue qui est coupée au\nmilieu de la phrase.\n"
             "Une autre phrase longue qui continue sur\nla ligne suivante.\n\nFin")
    assert heuristic_paragraphs(lines) == ("Une ligne assez longue qui est coupée au milieu de la phrase.\n\n"
                                           "Une autre phrase longue qui continue sur la ligne suivante.\n\nFin")
