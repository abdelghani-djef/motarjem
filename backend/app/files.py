"""Uploaded files: what they are, the text of PDF pages, and images ready for the AI or for OCR."""

import io
import unicodedata
import zipfile
from typing import Literal

import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()  # iPhone photos (HEIC/HEIF)
Image.MAX_IMAGE_PIXELS = 60_000_000  # refuse decompression bombs

Kind = Literal["word", "pdf", "image"]

# Long side in pixels for page images: enough to read normal print, and a page costs about
# 2,000 tokens of the vision model's 8,000-a-minute free budget.
MAX_IMAGE_SIDE = 1500
SCANNED_CHARS = 40  # a PDF page with less text than this is treated as a scan


class UnsupportedFile(ValueError):
    pass


def detect_kind(content: bytes, filename: str) -> Kind:
    name = filename or "This file"
    if content.startswith(b"%PDF"):
        return "pdf"
    if content.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if "word/document.xml" in archive.namelist():
                    return "word"
        except zipfile.BadZipFile:
            pass
        raise UnsupportedFile(f"{name} is not a Word document (.docx).")
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        raise UnsupportedFile(f"{name} is an old Word file (.doc). Open it in Word and save it as .docx first.")
    try:
        with Image.open(io.BytesIO(content)) as img:
            img.verify()
        return "image"
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
        raise UnsupportedFile(f"{name} is not a Word file, a PDF or an image.") from error


def clean_text(text: str) -> str:
    """Arabic from PDFs often comes as "presentation forms" (one code per letter shape): back to normal letters."""
    if any("ﭐ" <= c <= "﷿" or "ﹰ" <= c <= "﻿" for c in text):
        text = unicodedata.normalize("NFKC", text)
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")


def pdf_pages(content: bytes) -> list[str]:
    """Text of every page ("" for pages that are only an image)."""
    try:
        pdf = pdfium.PdfDocument(content)
    except pdfium.PdfiumError as error:
        raise UnsupportedFile("This PDF could not be opened. It may be damaged or password-protected.") from error
    try:
        pages = []
        for i in range(len(pdf)):
            page = pdf[i]
            textpage = page.get_textpage()
            pages.append(clean_text(textpage.get_text_bounded()).strip())
            textpage.close()
            page.close()
        return pages
    finally:
        pdf.close()


def pdf_page_count(content: bytes) -> int:
    pdf = pdfium.PdfDocument(content)
    try:
        return len(pdf)
    finally:
        pdf.close()


def pdf_page_image(content: bytes, index: int) -> bytes:
    pdf = pdfium.PdfDocument(content)
    try:
        page = pdf[index]
        width, height = page.get_size()
        image = page.render(scale=min(3.0, MAX_IMAGE_SIDE / max(width, height))).to_pil()
        page.close()
        return _to_jpeg(image)
    finally:
        pdf.close()


def prepare_image(content: bytes) -> bytes:
    """Upright, RGB, at most MAX_IMAGE_SIDE pixels, JPEG."""
    with Image.open(io.BytesIO(content)) as img:
        img.seek(0)  # first frame of GIF/TIFF
        return _to_jpeg(ImageOps.exif_transpose(img))


def _to_jpeg(img: Image.Image) -> bytes:
    if img.mode not in ("RGB", "L"):
        background = Image.new("RGB", img.size, "white")
        rgba = img.convert("RGBA")
        background.paste(rgba, mask=rgba.split()[-1])
        img = background
    img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    out = io.BytesIO()
    img.convert("RGB").save(out, format="JPEG", quality=85, optimize=True)
    return out.getvalue()


class OCRUnavailable(RuntimeError):
    pass


def ocr_text(jpeg: bytes) -> str:
    """Plain text with Tesseract (Arabic, French, English): the backup when the vision AI is unavailable."""
    try:
        import pytesseract

        with Image.open(io.BytesIO(jpeg)) as img:
            return pytesseract.image_to_string(ImageOps.grayscale(img), lang="ara+fra+eng", timeout=90)
    except (ImportError, OSError, RuntimeError) as error:
        raise OCRUnavailable(str(error)) from error
