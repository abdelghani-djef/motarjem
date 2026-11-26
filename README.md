# Motarjem · مترجم

Translates documents between **Arabic, French and English**, and turns **photos of pages into editable Word files**.
Download the result as Word or PDF.

**Live demo:** https://motarjem.35-180-91-97.sslip.io (no sign-up; two sample files are one click away)

## What it does

- **Word files (.docx)** are translated in place: styles, tables, lists, images, headers and footers stay as they were;
  only the words change. Bold or linked words inside a sentence keep their formatting.
- **PDFs and photos** (phone pictures, scans, screenshots) are read page by page and rebuilt as a clean Word document
  with headings, paragraphs, lists and tables, translated or left in their original language.
- **Arabic is handled properly:** paragraphs, tables and pages switch to right-to-left. Text without Arabic letters
  (prices, codes) stays left-to-right. Word's separate size and bold settings for Arabic are filled in, so headings
  keep their size.
- **Review before download:** every passage is shown next to the original. Edits go into the Word and PDF files.
- **Glossary:** terms that must always be translated the same way (`devis = quotation`).

## How it works

```mermaid
flowchart LR
    A[Word file] -->|paragraphs + formatting tags| T
    B[PDF with text] -->|text, rebuilt into blocks by AI| T
    C[Photo or scan<br/>or Arabic PDF page] -->|read by vision AI<br/>Tesseract as backup| T
    T[Translate in batches<br/>3 AI models in parallel] --> R[Review and edit]
    R --> W[Word .docx]
    W -->|LibreOffice| P[PDF]
```

- AI by [Groq](https://groq.com): `openai/gpt-oss-120b`, `qwen/qwen3.8-27b` (also reads images) and `openai/gpt-oss-20b`.
  On the free plan each model has its own budget of 8,000 tokens a minute. Batches are therefore shared out over
  the three models. A model that is rate limited hands its batch to the others, and an unusable answer is split
  and retried, so one odd paragraph can't block a document.
- Inline formatting goes through the translation as tags (`Press <g2>Save</g2> to finish`). The model must return
  them in the same order, moving words between tags if needed. If it doesn't, the paragraph keeps its text and
  loses only the inline formatting.
- Text extracted from Arabic PDFs often comes out with letters in the wrong order, so Arabic PDF pages are read
  from the page image instead.

## Privacy

Nothing is written to disk. Uploads, results and LibreOffice's working files live in memory, and a document is
deleted an hour after its last use, or at once with *Delete from the server now*. There are no accounts and no
logs of document content. Text is sent to Groq for translation.

## Demo limits

Up to 20 MB per upload, 8,000 words per document, 30 PDF pages, and 10 photos or scanned/Arabic pages. Each
visitor can send 12 documents an hour.

## Stack

FastAPI · python-docx · pypdfium2 · Pillow · Tesseract · LibreOffice (headless) · React 19 · TypeScript · Tailwind 4 · Docker

## Run locally

```bash
# API (Python 3.12+, uv). PDF export needs LibreOffice (`soffice`) on the PATH; without it the PDF button is hidden.
cd backend
echo "GROQ_API_KEY=gsk_..." > .env
set -a; . ./.env; set +a
uv run uvicorn app.main:app --port 8030 --reload

# Web app, in another terminal: http://localhost:5173
cd frontend && npm install && npm run dev
```

Or everything in one container, LibreOffice included:

```bash
docker build -t motarjem .
docker run --rm -p 8031:8000 --env-file backend/.env motarjem   # http://localhost:8031
```

## Tests

```bash
cd backend && uv run pytest
```

## Deploy (small VPS behind a shared Caddy gateway)

The image is built on a workstation and loaded on the server:

```bash
docker build -t motarjem:latest .
docker save motarjem:latest | gzip | ssh SERVER 'gunzip | sudo docker load'
ssh SERVER 'cd ~/motarjem && sudo docker compose -f compose.vps.yml up -d'
```

`deploy/compose.vps.yml` runs the container on the external Docker network `web` with a 500 MB memory limit, and
`/tmp` in memory. The gateway routes the app's address to `motarjem:8000`.
