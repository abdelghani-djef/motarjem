import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import convert, groq, jobs, langs, reader
from .files import UnsupportedFile, detect_kind

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

MAX_UPLOAD = 20 * 1024 * 1024
JOBS_PER_HOUR = 12
CSRF_HEADER, CSRF_VALUE = "x-requested-with", "motarjem"


@asynccontextmanager
async def lifespan(_: FastAPI):
    async def sweep():
        while True:
            await asyncio.sleep(60)
            jobs.forget_old()

    task = asyncio.create_task(sweep())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(title="Motarjem", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def guard(request: Request, call_next):
    """Changes must come from our own page: other sites can't add this header without the browser asking first."""
    if (request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/")
            and request.headers.get(CSRF_HEADER) != CSRF_VALUE):
        return JSONResponse({"error": "Request refused."}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    return response


@app.exception_handler(HTTPException)
async def http_error(_: Request, error: HTTPException) -> JSONResponse:
    return JSONResponse({"error": error.detail}, status_code=error.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
    return JSONResponse({"error": "Invalid request."}, status_code=422)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/config")
def config() -> dict:
    return {
        "languages": langs.NAMES,
        "ai": groq.available(),
        "pdf_export": convert.available(),
        "limits": {"upload_mb": MAX_UPLOAD // (1024 * 1024), "words": jobs.MAX_WORDS, "pdf_pages": reader.MAX_PDF_PAGES,
                   "scanned_pages": reader.MAX_SCANNED_PAGES, "keep_minutes": jobs.KEEP_S // 60},
    }


_recent: dict[str, list[float]] = {}


def _rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else ""
    moment = time.monotonic()
    recent = [t for t in _recent.get(ip, []) if moment - t < 3600]
    if len(recent) >= JOBS_PER_HOUR:
        raise HTTPException(429, f"The demo allows {JOBS_PER_HOUR} documents an hour. Please try again later.")
    _recent[ip] = recent + [moment]


@app.post("/api/jobs", status_code=201)
async def create_job(request: Request, files: Annotated[list[UploadFile], File()],
                     target: Annotated[str, Form()] = "none", glossary: Annotated[str, Form(max_length=4000)] = "") -> dict:
    if target not in (*langs.NAMES, "none"):
        raise HTTPException(422, "Unknown language.")
    if not files:
        raise HTTPException(422, "Choose a file.")
    contents, kinds, size = [], [], 0
    for upload in files[:reader.MAX_SCANNED_PAGES + 1]:
        data = await upload.read(MAX_UPLOAD + 1)
        size += len(data)
        if size > MAX_UPLOAD:
            raise HTTPException(413, f"Files up to {MAX_UPLOAD // (1024 * 1024)} MB in total, please.")
        try:
            kinds.append(detect_kind(data, upload.filename or ""))
        except UnsupportedFile as error:
            raise HTTPException(415, str(error)) from None
        contents.append(data)
    if len(files) > 1 and set(kinds) != {"image"}:
        raise HTTPException(422, "Send one Word or PDF file at a time. Several files are only possible for photos.")
    kind = "images" if kinds[0] == "image" else kinds[0]
    if kind == "word" and target == "none":
        raise HTTPException(422, "Choose the language to translate this Word file into.")
    if kind == "images" and len(files) > reader.MAX_SCANNED_PAGES:
        raise HTTPException(422, f"Up to {reader.MAX_SCANNED_PAGES} photos at a time, please.")
    if not groq.available():
        raise HTTPException(503, "The AI service isn't configured on this server.")
    _rate_limit(request)
    jobs.forget_old()
    job = jobs.start(jobs.Job(filename=files[0].filename or "document", kind=kind,
                              target=None if target == "none" else target, glossary=glossary, files=contents))
    return {"id": job.id}


def _job(job_id: str) -> jobs.Job:
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "This document is no longer on the server (files are deleted after an hour).")
    return job


@app.get("/api/jobs/{job_id}")
def read_job(job_id: str) -> dict:
    job = _job(job_id)
    out = {
        "id": job.id, "status": job.status, "filename": job.filename, "kind": job.kind, "target": job.target,
        "translated": job.translated, "source_lang": job.source_lang, "done": job.done, "total": job.total,
        "warnings": job.warnings, "error": job.error,
    }
    if job.status == "ready":
        out["segments"] = [
            {"id": s.id, "source": s.plain_source, "target": s.plain_target, "edited": s.edited, "failed": s.failed,
             "rtl_source": langs.is_rtl(s.plain_source),
             "rtl_target": langs.is_rtl(s.plain_target) if s.target is not None else langs.is_rtl(s.plain_source)}
            for s in job.doc.segments]
    return out


class SegmentIn(BaseModel):
    target: str = Field(max_length=20000)


@app.patch("/api/jobs/{job_id}/segments/{segment_id}")
def edit_segment(job_id: str, segment_id: int, body: SegmentIn) -> dict:
    job = _job(job_id)
    if job.status != "ready" or not 0 <= segment_id < len(job.doc.segments):
        raise HTTPException(404, "Passage not found.")
    segment = job.doc.segments[segment_id]
    segment.target, segment.edited, segment.failed = body.target, True, False
    job.outputs.clear()
    return {"ok": True}


@app.get("/api/jobs/{job_id}/file")
async def download(job_id: str, format: str = "docx") -> Response:
    job = _job(job_id)
    if job.status != "ready":
        raise HTTPException(409, "The document isn't ready yet.")
    if format not in ("docx", "pdf"):
        raise HTTPException(422, "Format must be docx or pdf.")
    try:
        data = await job.output(format)
    except convert.ConversionUnavailable as error:
        raise HTTPException(503, str(error)) from None
    media = ("application/pdf" if format == "pdf"
             else "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    name = job.output_name(format)
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "")
    return Response(data, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "no-store"})


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str) -> dict:
    job = jobs.JOBS.get(job_id)
    if job:
        jobs.forget(job)
    return {"ok": True}


# The built React app, served from the same container in production.
_static = Path(os.environ.get("STATIC_DIR", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
if _static.is_dir():
    app.mount("/assets", StaticFiles(directory=_static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(404, "Not found.")
        file = (_static / path).resolve()
        if path and file.is_file() and _static.resolve() in file.parents:
            return FileResponse(file)
        return FileResponse(_static / "index.html")
