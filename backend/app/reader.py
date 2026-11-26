"""Reading PDFs and photos into blocks, page by page.

- PDF pages with a text layer: the text is extracted, then an AI rebuilds paragraphs, headings, lists
  and tables from it (extracted PDF text has line breaks in the middle of sentences).
- Scanned pages and photos: the vision AI reads the image directly.
When the AI is unavailable, simpler fallbacks keep the document usable: line-joining rules for PDF text,
Tesseract OCR for images. The user is told which pages to check.
"""

import asyncio
import logging
import re
from collections.abc import Callable

from . import groq, langs
from .blocks import LAYOUT_RULES, PAGE_SCHEMA, BlockDoc
from .files import SCANNED_CHARS, OCRUnavailable, ocr_text, pdf_page_image, pdf_pages, prepare_image
from .translate import estimate_tokens

log = logging.getLogger("motarjem.reader")

MAX_PDF_PAGES = 30
MAX_SCANNED_PAGES = 10  # pages read by the vision AI in one document (its free budget is small)
MAX_WAIT_S = 60

Progress = Callable[[int, int], None]

VISION_PROMPT = f"""You transcribe photographed or scanned document pages into structured blocks.
Copy the text exactly as written, in its original language (Arabic, French, English or any other): do not
translate, summarise or correct it. Follow the page's reading order (Arabic pages start at the top right).
Include legible handwriting. Write [?] for a word you cannot read.
{LAYOUT_RULES}"""

STRUCTURE_PROMPT = f"""You receive the raw text of one PDF page, extracted by a program: lines may be cut in the
middle of sentences and tables may be flattened into lines. Rebuild it as structured blocks in reading order.
Copy the words exactly, in their original language: do not translate, summarise, correct or add anything.
{LAYOUT_RULES}"""


class TooBig(ValueError):
    pass


def _letters(text: str) -> int:
    return len(re.findall(r"\w", text))


def _block_letters(blocks: list[dict]) -> int:
    return sum(_letters(b.get("text") or "") + sum(_letters(c) for row in b.get("rows") or [] for c in row)
               for b in blocks)


async def _with_retries(model: groq.Model, messages: list[dict], max_tokens: int) -> list[dict] | None:
    for attempt in range(3):
        try:
            answer = await groq.call(model, messages, PAGE_SCHEMA, max_tokens)
            blocks = answer.get("blocks")
            return blocks if isinstance(blocks, list) else None
        except groq.RateLimited as limited:
            if limited.wait is None or limited.wait > MAX_WAIT_S:
                return None
            await asyncio.sleep(limited.wait + 0.3)
        except groq.BadReply as error:
            log.warning("%s", error)
            if attempt:
                return None
        except groq.ModelDown as error:
            log.warning("%s", error)
            return None
    return None


async def structure_page(text: str) -> list[dict] | None:
    """Blocks rebuilt from extracted PDF text, or None if no model managed (or one dropped text)."""
    max_tokens = min(8000, int(estimate_tokens(text) * 1.5) + 900)
    for model in groq.STRUCTURERS:
        blocks = await _with_retries(model, [
            {"role": "system", "content": STRUCTURE_PROMPT},
            {"role": "user", "content": text},
        ], max_tokens)
        if blocks is not None and _block_letters(blocks) >= 0.8 * _letters(text):
            return blocks
        if blocks is not None:
            log.warning("%s left out text while rebuilding a page", model.id)
    return None


def heuristic_paragraphs(text: str) -> str:
    """Rebuilds paragraphs from PDF lines without AI: a line ending a sentence and shorter than the
    longest lines ends its paragraph. Returns paragraphs separated by blank lines."""
    lines = [line.strip() for line in text.split("\n")]
    longest = max((len(line) for line in lines), default=0)
    paragraphs: list[str] = []
    current = ""
    for line in lines:
        if not line:
            if current:
                paragraphs.append(current)
            current = ""
            continue
        if current.endswith("-") and not current.endswith(" -"):
            current = current[:-1] + line
        else:
            current = f"{current} {line}".strip()
        if line[-1] in ".!?:؟؛" and len(line) < 0.8 * longest:
            paragraphs.append(current)
            current = ""
    if current:
        paragraphs.append(current)
    return "\n\n".join(paragraphs)


_vision_lock = asyncio.Lock()  # one vision request at a time: the model's minute budget fits about two pages


async def read_image(jpeg: bytes) -> tuple[list[dict] | None, str | None]:
    """(blocks from the vision AI, None) or (None, plain text from Tesseract)."""
    async with _vision_lock:
        blocks = await _with_retries(groq.VISION, [
            {"role": "system", "content": VISION_PROMPT},
            {"role": "user", "content": [{"type": "text", "text": "Transcribe this page."}, groq.image_part(jpeg)]},
        ], 4000)
    if blocks:
        return blocks, None
    try:
        return None, await asyncio.to_thread(ocr_text, jpeg)
    except OCRUnavailable as error:
        log.warning("tesseract unavailable: %s", error)
        return None, ""


async def read_pdf(content: bytes, progress: Progress) -> tuple[BlockDoc, list[str]]:
    pages = await asyncio.to_thread(pdf_pages, content)
    if len(pages) > MAX_PDF_PAGES:
        raise TooBig(f"This PDF has {len(pages)} pages. The demo reads up to {MAX_PDF_PAGES} pages per file.")
    # Scanned pages have no text to extract. Arabic text pages are read from the image too: PDF text
    # extraction often returns Arabic words in reverse letter order, while the page image is unambiguous.
    scanned = [i for i, text in enumerate(pages) if len(text) < SCANNED_CHARS or langs.detect(text) == "ar"]
    if len(scanned) > MAX_SCANNED_PAGES:
        raise TooBig(f"This PDF has {len(scanned)} scanned or Arabic pages. The demo reads up to {MAX_SCANNED_PAGES} "
                     "of those per file: split it and send the parts one by one.")

    done = 0
    results: list[tuple[list[dict] | None, str | None]] = [(None, None)] * len(pages)
    rough: list[int] = []
    structuring = asyncio.Semaphore(2)

    async def one(index: int) -> None:
        nonlocal done
        text = pages[index]
        if index in scanned:
            jpeg = await asyncio.to_thread(pdf_page_image, content, index)
            results[index] = await read_image(jpeg)
        else:
            async with structuring:
                blocks = await structure_page(text)
            results[index] = (blocks, None) if blocks else (None, heuristic_paragraphs(text))
        if results[index][0] is None:
            rough.append(index + 1)
        done += 1
        progress(done, len(pages))

    progress(0, len(pages))
    await asyncio.gather(*(one(i) for i in range(len(pages))))
    doc = BlockDoc()
    for blocks, plain in results:
        if blocks is not None:
            doc.add_page(blocks)
        else:
            doc.add_plain_page(plain or "")
    return doc, _rough_warning(sorted(rough), len(pages))


async def read_images(images: list[bytes], progress: Progress) -> tuple[BlockDoc, list[str]]:
    if len(images) > MAX_SCANNED_PAGES:
        raise TooBig(f"The demo reads up to {MAX_SCANNED_PAGES} photos at a time.")
    doc = BlockDoc()
    rough = []
    progress(0, len(images))
    for index, content in enumerate(images):
        jpeg = await asyncio.to_thread(prepare_image, content)
        blocks, plain = await read_image(jpeg)
        if blocks is not None:
            doc.add_page(blocks)
        else:
            doc.add_plain_page(plain or "")
            rough.append(index + 1)
        progress(index + 1, len(images))
    return doc, _rough_warning(rough, len(images))


def _rough_warning(pages: list[int], total: int) -> list[str]:
    if not pages:
        return []
    which = "the document" if total == 1 else (
        f"page {pages[0]}" if len(pages) == 1 else "pages " + ", ".join(map(str, pages)))
    return [f"The AI was busy, so {which} was read with basic text recognition: headings, lists and tables "
            "may be missing there. Check it in the review list."]
