"""The translation queue and the HTTP API, with Groq replaced by fakes."""

import asyncio
import io
import time

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app import groq, jobs, main
from app.segments import Segment
from app.translate import TranslationFailed, translate

HEADERS = {"X-Requested-With": "motarjem"}


def fake_call(behaviour):
    """A stand-in for groq.call: behaviour(model, texts) returns translations or raises."""
    async def call(model, messages, schema, max_tokens, user=""):
        import json

        texts = json.loads(messages[1]["content"])["segments"]
        return {"translations": behaviour(model, texts)}
    return call


def test_translates_all_segments_once_per_distinct_text(monkeypatch):
    seen = []

    def behaviour(model, texts):
        seen.extend(texts)
        return [f"EN:{t}" for t in texts]

    monkeypatch.setattr(groq, "call", fake_call(behaviour))
    segments = [Segment(0, "Bonjour"), Segment(1, "Merci"), Segment(2, "Bonjour"), Segment(3, "123")]
    warnings = asyncio.run(translate(segments, "en"))
    assert [s.target for s in segments] == ["EN:Bonjour", "EN:Merci", "EN:Bonjour", None]
    assert sorted(seen) == ["Bonjour", "Merci"] and warnings == []


def test_bad_answers_are_split_and_retried_on_other_models(monkeypatch):
    def behaviour(model, texts):
        if model.id == groq.GPT_OSS_120B.id and len(texts) > 1:
            return texts[:1]  # wrong count: unusable
        if "poison" in texts[0]:
            raise groq.BadReply("cannot")
        return [t.upper() for t in texts]

    monkeypatch.setattr(groq, "call", fake_call(behaviour))
    segments = [Segment(i, t) for i, t in enumerate(["un", "deux", "poison", "quatre"])]
    warnings = asyncio.run(translate(segments, "en"))
    assert [s.target for s in segments] == ["UN", "DEUX", None, "QUATRE"]
    assert segments[2].failed and "could not be translated" in warnings[0]


def test_rate_limited_model_hands_its_work_to_the_others(monkeypatch):
    def behaviour(model, texts):
        if model.id == groq.GPT_OSS_120B.id:
            raise groq.RateLimited(3600)  # daily budget spent
        return [f"ok {t}" for t in texts]

    monkeypatch.setattr(groq, "call", fake_call(behaviour))
    segments = [Segment(0, "texte")]
    asyncio.run(translate(segments, "en"))
    assert segments[0].target == "ok texte"


def test_nothing_translated_raises(monkeypatch):
    def behaviour(model, texts):
        raise groq.RateLimited(None)

    monkeypatch.setattr(groq, "call", fake_call(behaviour))
    with pytest.raises(TranslationFailed):
        asyncio.run(translate([Segment(0, "texte")], "en"))


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setattr(groq, "call", fake_call(lambda model, texts: [f"[ar] {t}" for t in texts]))
    main._recent.clear()
    jobs.JOBS.clear()
    with TestClient(main.app, headers=HEADERS) as test_client:
        yield test_client


def docx_bytes() -> bytes:
    doc = Document()
    doc.add_paragraph("Bonjour tout le monde, ceci est un essai.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def wait_ready(client, job_id):
    for _ in range(100):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("ready", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_word_job_end_to_end(client):
    response = client.post("/api/jobs", files={"files": ("essai.docx", docx_bytes())}, data={"target": "ar"})
    assert response.status_code == 201, response.text
    job = wait_ready(client, response.json()["id"])
    assert job["status"] == "ready" and job["source_lang"] == "fr" and job["translated"]
    segment = job["segments"][0]
    assert segment["target"].startswith("[ar] ")

    assert client.patch(f"/api/jobs/{job['id']}/segments/0", json={"target": "نص معدل"}).status_code == 200
    download = client.get(f"/api/jobs/{job['id']}/file?format=docx")
    assert download.status_code == 200
    assert "essai-ar.docx" in download.headers["content-disposition"]
    assert Document(io.BytesIO(download.content)).paragraphs[0].text == "نص معدل"

    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_refuses_requests_without_the_header(client):
    response = TestClient(main.app).post("/api/jobs", files={"files": ("a.docx", docx_bytes())}, data={"target": "ar"})
    assert response.status_code == 403


def test_refuses_unknown_files_and_word_without_language(client):
    bad = client.post("/api/jobs", files={"files": ("a.txt", b"hello")}, data={"target": "en"})
    assert bad.status_code == 415
    no_language = client.post("/api/jobs", files={"files": ("a.docx", docx_bytes())}, data={"target": "none"})
    assert no_language.status_code == 422


def test_same_language_is_not_translated(client):
    response = client.post("/api/jobs", files={"files": ("a.docx", docx_bytes())}, data={"target": "fr"})
    job = wait_ready(client, response.json()["id"])
    assert job["status"] == "ready" and not job["translated"] and "already" in job["warnings"][0]


def test_rate_limit_per_visitor(client):
    for _ in range(main.JOBS_PER_HOUR):
        assert client.post("/api/jobs", files={"files": ("a.docx", docx_bytes())}, data={"target": "en"}).status_code == 201
    assert client.post("/api/jobs", files={"files": ("a.docx", docx_bytes())}, data={"target": "en"}).status_code == 429
