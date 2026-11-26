"""Word to PDF with LibreOffice, so the PDF looks exactly like the Word file (Arabic shaping included)."""

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

log = logging.getLogger("motarjem.convert")

TIMEOUT_S = 120
# One conversion at a time: LibreOffice needs ~150 MB while it runs, and the server is small.
_lock = asyncio.Lock()
_PROFILE = Path(tempfile.gettempdir()) / "motarjem-libreoffice"


class ConversionUnavailable(RuntimeError):
    pass


def available() -> bool:
    return shutil.which("soffice") is not None


async def docx_to_pdf(docx: bytes) -> bytes:
    soffice = shutil.which("soffice")
    if soffice is None:
        raise ConversionUnavailable("PDF export isn't installed on this server.")
    async with _lock:
        with tempfile.TemporaryDirectory(prefix="motarjem-") as folder:
            source = Path(folder) / "document.docx"
            source.write_bytes(docx)
            process = await asyncio.create_subprocess_exec(
                soffice, f"-env:UserInstallation=file://{_PROFILE}", "--headless", "--norestore", "--nologo",
                "--convert-to", "pdf", "--outdir", folder, str(source),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            try:
                _, error = await asyncio.wait_for(process.communicate(), TIMEOUT_S)
            except TimeoutError:
                process.kill()
                await process.wait()
                raise ConversionUnavailable("Making the PDF took too long. Download the Word file instead.") from None
            result = Path(folder) / "document.pdf"
            if process.returncode != 0 or not result.exists():
                log.warning("soffice failed (%s): %s", process.returncode, error.decode(errors="replace")[:500])
                raise ConversionUnavailable("The PDF could not be made. Download the Word file instead.")
            return result.read_bytes()
