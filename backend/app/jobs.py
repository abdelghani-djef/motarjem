"""Translation jobs, kept in memory only: nothing is written to disk, and a job (with the uploaded file
and its results) is forgotten an hour after it was last used, or at once when the user deletes it."""

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass, field
from pathlib import PurePath

from . import convert, langs, reader, translate
from .blocks import BlockDoc
from .files import UnsupportedFile
from .word import NotAWordFile, WordDoc

log = logging.getLogger("motarjem.jobs")

KEEP_S = 60 * 60
MAX_WORDS = 8000
RUNNING = asyncio.Semaphore(2)  # documents processed at the same time; the others wait their turn


@dataclass
class Job:
    filename: str
    kind: str  # word, pdf, images
    target: str | None  # None: make an editable document without translating
    glossary: str = ""
    files: list[bytes] = field(default_factory=list)
    id: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    status: str = "queued"  # queued, reading, translating, ready, failed
    done: int = 0
    total: int = 0
    source_lang: str | None = None
    translated: bool = False
    doc: WordDoc | BlockDoc | None = None
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    touched: float = field(default_factory=time.monotonic)
    outputs: dict[str, bytes] = field(default_factory=dict)
    task: asyncio.Task | None = None

    def progress(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def output_name(self, extension: str) -> str:
        stem = PurePath(self.filename).stem[:80] or "document"
        suffix = self.target if self.translated and self.target else "text"
        return f"{stem}-{suffix}.{extension}"

    async def output(self, extension: str) -> bytes:
        if extension not in self.outputs:
            if extension == "docx":
                if isinstance(self.doc, WordDoc):
                    data = await asyncio.to_thread(self.doc.render, self.target if self.translated else None)
                else:
                    data = await asyncio.to_thread(self.doc.render, self.target if self.translated else None,
                                                   self.source_lang)
            else:
                data = await convert.docx_to_pdf(await self.output("docx"))
            self.outputs[extension] = data
        return self.outputs[extension]


JOBS: dict[str, Job] = {}


def get(job_id: str) -> Job | None:
    job = JOBS.get(job_id)
    if job:
        job.touched = time.monotonic()
    return job


def forget(job: Job) -> None:
    if job.task and not job.task.done():
        job.task.cancel()
    JOBS.pop(job.id, None)


def forget_old() -> None:
    limit = time.monotonic() - KEEP_S
    for job in [j for j in JOBS.values() if j.touched < limit]:
        forget(job)


def start(job: Job) -> Job:
    JOBS[job.id] = job
    job.task = asyncio.create_task(_run(job))
    return job


def _words(doc: WordDoc | BlockDoc) -> int:
    return sum(len(s.plain_source.split()) for s in doc.segments)


async def _run(job: Job) -> None:
    async with RUNNING:
        try:
            job.status = "reading"
            if job.kind == "word":
                job.doc = await asyncio.to_thread(WordDoc.read, job.files[0])
            elif job.kind == "pdf":
                job.doc, warnings = await reader.read_pdf(job.files[0], job.progress)
                job.warnings += warnings
            else:
                job.doc, warnings = await reader.read_images(job.files, job.progress)
                job.warnings += warnings
            job.files = []  # the Word file stays inside job.doc, the rest isn't needed any more

            if not job.doc.segments:
                raise reader.TooBig("No text was found in this document.")
            words = _words(job.doc)
            if words > MAX_WORDS:
                raise reader.TooBig(f"This document has about {words:,} words. The demo translates up to "
                                    f"{MAX_WORDS:,} words (around 16 pages) per file.")
            job.source_lang = langs.detect(job.doc.text())

            if job.target and job.source_lang == job.target:
                job.warnings.append(f"This document already seems to be in {langs.NAMES[job.target]}, so it was "
                                    "not translated.")
            elif job.target:
                job.status = "translating"
                job.progress(0, len({s.source for s in job.doc.segments}))
                job.warnings += await translate.translate(job.doc.segments, job.target, job.glossary, job.progress)
                job.translated = True
            job.status = "ready"
        except (reader.TooBig, UnsupportedFile, NotAWordFile, translate.TranslationFailed) as error:
            job.status, job.error = "failed", str(error)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("job %s failed", job.id)
            job.status, job.error = "failed", "Something went wrong while processing this file. Please try again."
        finally:
            job.files = []
