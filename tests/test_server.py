from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from medical_rag.config import Settings
from medical_rag.server import create_app


def _wait_until(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def test_patient_and_developer_views_are_separate(tmp_path) -> None:
    settings = Settings(
        root_dir=Path(__file__).resolve().parents[1],
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings))

    patient = client.get("/")
    developer = client.get("/dev")

    assert patient.status_code == developer.status_code == 200
    assert "Stroke Companion" in patient.text
    assert 'id="top-k"' not in patient.text
    assert 'id="eval-run-button"' not in patient.text
    assert 'id="ingest-button"' not in patient.text
    assert 'id="top-k"' in developer.text
    assert 'id="eval-run-button"' in developer.text
    assert 'id="ingest-button"' in developer.text
    assert client.get("/static/patient.js").status_code == 200
    assert client.get("/static/dev.js").status_code == 200
    assert client.get("/static/dev.css").status_code == 200
    assert client.get("/static/icons.svg").status_code == 200
    assert client.get("/static/evidence.js").status_code == 200
    assert client.get("/static/evidence.css").status_code == 200


def test_original_pdf_opens_inline_from_cited_chunk_and_disappears_when_deleted(tmp_path):
    import fitz

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    pdf = corpus / "education.pdf"
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "Stroke recovery education uses plain language and written reminders.")
        document.save(pdf)
    settings = Settings(root_dir=tmp_path, corpus_dir=corpus, index_path=tmp_path / "index.json", embedding_backend="hash", auth_disabled=True)
    client = TestClient(create_app(settings))
    assert client.post("/ingest", json={}).status_code == 200
    answer = client.post("/ask", json={"question": "What supports stroke recovery education?"}).json()
    citation = answer["citations"][0]
    assert citation["page"] == 1
    assert citation["text"]
    assert "source_path" not in citation
    response = client.get(citation["document_url"])
    assert response.status_code == 200
    assert response.content == pdf.read_bytes()
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.headers["x-content-type-options"] == "nosniff"
    pdf.unlink()
    assert client.get(citation["document_url"]).status_code == 404
    assert client.get("/evidence/nonexistent/document").status_code == 404


def test_pdf_route_never_serves_an_indexed_path_outside_corpus(tmp_path):
    from medical_rag.embeddings import HashingEmbeddingModel
    from medical_rag.types import Chunk
    from medical_rag.vector_store import VectorStore

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    outside = tmp_path / "private.pdf"
    outside.write_bytes(b"%PDF-1.7\nprivate")
    settings = Settings(root_dir=tmp_path, corpus_dir=corpus, index_path=tmp_path / "index.json", embedding_backend="hash")
    VectorStore.build(settings.index_path, [Chunk("unsafe", "Stroke.", {"source_path": str(outside)})], HashingEmbeddingModel()).save()
    client = TestClient(create_app(settings))
    response = client.get("/evidence/unsafe/document")
    assert response.status_code == 404
    assert "private" not in response.text


def test_library_api_curates_filters_and_rejects_stale_editor_revisions(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "pilot.txt").write_text("Education pilot used written reminders for caregivers.")
    settings = Settings(root_dir=tmp_path, corpus_dir=corpus, index_path=tmp_path / "index.json", embedding_backend="hash", source_catalog_path=tmp_path / "catalog.json", auth_disabled=True)
    client = TestClient(create_app(settings))
    assert client.post("/ingest", json={}).status_code == 200
    library = client.get("/library").json()
    assert library["documents"][0]["metadata"]["status"] == "unreviewed"
    payload = {"source_id": "pilot.txt", "revision": library["revision"], "metadata": {"document_type": "guideline", "status": "current", "populations": ["Adults"], "topics": ["Education"], "jurisdiction": "Canada", "publication_date": "2025-02-01", "document_version": "2"}}
    assert client.post("/library/documents", json=payload).status_code == 200
    assert client.post("/library/documents", json=payload).status_code == 409
    updated = client.get("/library").json()
    assert updated["facets"]["populations"] == ["adults"]
    response = client.post("/ask", json={"question": "What did the education pilot use?", "library_filters": {"document_types": ["guideline"], "populations": ["adults"]}})
    assert response.status_code == 200
    assert response.json()["citations"][0]["document_version"] == "2"
    empty = client.post("/ask", json={"question": "Education pilot", "library_filters": {"populations": ["children"]}}).json()
    assert empty["citations"] == []
    assert client.post("/ask", json={"question": "Education", "library_filters": {"include_inactive": True}}).status_code == 400
    invalid = {**payload, "revision": updated["revision"], "metadata": {"status": "withdrawn"}}
    assert client.post("/library/documents", json=invalid).status_code == 422
    unknown = {**payload, "revision": updated["revision"], "source_id": "not-indexed.pdf"}
    assert client.post("/library/documents", json=unknown).status_code == 404


def test_patient_status_checks_index_without_provider_call(tmp_path, monkeypatch) -> None:
    def unexpected_provider_call(*args, **kwargs):
        raise AssertionError("Patient status must not query Ollama")

    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    monkeypatch.setattr("medical_rag.server.list_ollama_models", unexpected_provider_call)
    client = TestClient(create_app(settings))

    assert client.get("/status").json() == {"ready": False}
    settings.index_path.touch()
    response = client.get("/status")
    assert response.status_code == 200
    assert response.json() == {"ready": True}


def test_ready_reflects_index_without_provider_call(tmp_path, monkeypatch) -> None:
    def unexpected_provider_call(*args, **kwargs):
        raise AssertionError("Readiness must not query Ollama")

    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    monkeypatch.setattr("medical_rag.server.list_ollama_models", unexpected_provider_call)
    client = TestClient(create_app(settings))

    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "index_exists": False}

    settings.index_path.touch()
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "index_exists": True}


def test_ready_reports_unreachable_qdrant_as_not_ready(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
        vector_store_backend="qdrant",
        qdrant_url="http://127.0.0.1:9",
        qdrant_timeout_seconds=1.0,
    )
    client = TestClient(create_app(settings))

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "index_exists": None}


def test_missing_developer_view_returns_not_found(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings))

    assert client.get("/dev").status_code == 404


def test_health_reports_api_configuration_without_secret(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
        generation_backend="api",
        api_key="secret-key",
        api_base_url="https://api.example.test/v1",
        api_generation_model="chat-model",
        api_embedding_model="embed-model",
        api_max_output_tokens=500,
        api_reasoning_effort="low",
        api_max_retries=3,
        request_timeout_seconds=90,
    )
    client = TestClient(create_app(settings))

    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["generation_model"] == "api:chat-model"
    assert payload["api_base_url"] == "https://api.example.test/v1"
    assert payload["api_key_configured"] is True
    assert payload["api_generation_model"] == "chat-model"
    assert payload["api_embedding_model"] == "embed-model"
    assert payload["api_max_output_tokens"] == 500
    assert payload["api_reasoning_effort"] == "low"
    assert payload["api_max_retries"] == 3
    assert payload["request_timeout_seconds"] == 90
    assert "secret-key" not in response.text


def test_eval_questions_endpoint_returns_packaged_suite(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings))

    response = client.get("/eval/questions")

    assert response.status_code == 200
    payload = response.json()
    assert payload["version"] == 1
    assert any(item["id"] == "q2" for item in payload["questions"])


def test_eval_run_endpoint_scores_selected_question(tmp_path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "dysphagia_rehabilitation.txt").write_text(
        "Dysphagia after stroke is difficulty swallowing. Swallow rehabilitation may include "
        "texture modified foods and liquids for safer eating.",
        encoding="utf-8",
    )
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=corpus,
        index_path=tmp_path / ".rag" / "index.json",
        chunk_size_chars=400,
        chunk_overlap_chars=40,
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings))

    ingest_response = client.post("/ingest", json={})
    eval_response = client.post(
        "/eval/run",
        json={"question_ids": ["q2"], "top_k": 3, "answer_mode": "patient"},
    )

    assert ingest_response.status_code == 200
    assert eval_response.status_code == 200
    payload = eval_response.json()
    assert payload["summary"]["total_questions"] == 1
    assert payload["results"][0]["question_id"] == "q2"
    assert payload["results"][0]["retrieval_hit"] is True


def test_health_survives_unreachable_remote_embedding_service(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="remote",
        auth_disabled=True,
        embedding_service_url="http://127.0.0.1:9",
        embedding_service_timeout_seconds=1.0,
    )
    client = TestClient(create_app(settings))

    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["embedding_backend"] == "remote"
    assert payload["active_embedding_model"] is None
    assert "127.0.0.1:9" in payload["embedding_model_error"]


def test_health_survives_unreachable_qdrant(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
        vector_store_backend="qdrant",
        qdrant_url="http://127.0.0.1:9",
        qdrant_timeout_seconds=1.0,
    )
    client = TestClient(create_app(settings))

    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["vector_store_backend"] == "qdrant"
    assert payload["index_exists"] is None
    assert "127.0.0.1:9" in payload["vector_store_error"]

    ask = client.post("/ask", json={"question": "What is a stroke?"})
    assert ask.status_code == 400
    assert "Could not reach Qdrant" in ask.json()["detail"]


def test_sources_reports_vector_store_failure_as_json(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings))

    with patch(
        "medical_rag.pipeline.StrokeRAG.sources", side_effect=TimeoutError("timed out")
    ):
        response = client.get("/sources")

    assert response.status_code == 503
    assert "timed out" in response.json()["detail"]


def test_unhandled_errors_return_json(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings), raise_server_exceptions=False)

    with patch(
        "medical_rag.pipeline.StrokeRAG.ask", side_effect=TimeoutError("http://internal:6333")
    ):
        response = client.post("/ask", json={"question": "What is a stroke?"})

    assert response.status_code == 500
    assert "server log" in response.json()["detail"]
    assert "internal:6333" not in response.text


def test_request_failures_are_logged(tmp_path, caplog) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings), raise_server_exceptions=False)

    wrapped = RuntimeError("backend exploded")
    wrapped.__cause__ = TimeoutError("timed out after 120s")
    with caplog.at_level(logging.WARNING, logger="medical_rag"):
        with patch("medical_rag.pipeline.StrokeRAG.ask", side_effect=wrapped):
            assert client.post("/ask", json={"question": "What is a stroke?"}).status_code == 400
        with patch(
            "medical_rag.pipeline.StrokeRAG.ask", side_effect=FileNotFoundError("no index")
        ):
            assert client.post("/ask", json={"question": "What is a stroke?"}).status_code == 409
        with patch(
            "medical_rag.pipeline.StrokeRAG.sources", side_effect=TimeoutError("timed out")
        ):
            assert client.get("/sources").status_code == 503
        with patch(
            "medical_rag.pipeline.StrokeRAG.ask", side_effect=TimeoutError("http://internal:6333")
        ):
            assert client.post("/ask", json={"question": "What is a stroke?"}).status_code == 500

    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "Ask request failed" in m and "backend exploded" in m and "timed out after 120s" in m
        for m in messages
    )
    assert any("index not available" in m and "no index" in m for m in messages)
    assert any("Sources request failed" in m and "timed out" in m for m in messages)
    assert any("Unhandled error on POST /ask" in m and "internal:6333" in m for m in messages)


def test_background_ingestion_failure_is_logged(tmp_path, caplog) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings))

    with caplog.at_level(logging.INFO, logger="medical_rag"):
        with patch("medical_rag.pipeline.StrokeRAG.ingest", side_effect=RuntimeError("disk full")):
            assert client.post("/ingest", json={"background": True}).json()["accepted"] is True
            # The worker logs before it flips ``running``, so once this returns the record exists.
            assert _wait_until(lambda: not client.get("/ingest/status").json()["running"])

    assert client.get("/ingest/status").json()["last_error"] == "disk full"
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert any("Background ingestion failed" in r.getMessage() for r in errors)
    assert any(r.exc_info is not None for r in errors)


def _stream_events(client: TestClient, payload: dict) -> list[dict]:
    with client.stream("POST", "/ask/stream", json=payload) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["x-accel-buffering"] == "no"
        return [
            json.loads(line[len("data:"):])
            for line in response.iter_lines()
            if line.startswith("data:")
        ]


def test_ask_stream_sends_text_first_then_the_same_payload_as_ask(tmp_path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "pilot.txt").write_text(
        "Stroke recovery education uses plain language and written reminders for caregivers."
    )
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=corpus,
        index_path=tmp_path / "index.json",
        embedding_backend="hash",
        generation_backend="extractive",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings))
    assert client.post("/ingest", json={}).status_code == 200
    question = {"question": "What supports stroke recovery education?"}

    events = _stream_events(client, question)

    assert [event["type"] for event in events[:-1]] == ["delta"] * (len(events) - 1)
    assert events[-1]["type"] == "done"
    streamed = "".join(event["text"] for event in events if event["type"] == "delta")
    payload = events[-1]["payload"]
    # The deltas must reconstruct exactly the answer the final payload reports.
    assert streamed.strip() == payload["answer"]
    blocking = client.post("/ask", json=question).json()
    assert payload["answer"] == blocking["answer"]
    assert [c["id"] for c in payload["citations"]] == [c["id"] for c in blocking["citations"]]
    assert payload["generation_model"] == blocking["generation_model"]
    assert "generation_seconds" in payload["timings"]


def test_ask_stream_reports_failures_in_band_with_the_status_ask_would_return(tmp_path, caplog):
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path / "corpus",
        index_path=tmp_path / ".rag" / "index.json",
        embedding_backend="hash",
        auth_disabled=True,
    )
    client = TestClient(create_app(settings), raise_server_exceptions=False)

    with caplog.at_level(logging.WARNING, logger="medical_rag"):
        with patch(
            "medical_rag.pipeline.StrokeRAG.ask_stream", side_effect=FileNotFoundError("no index")
        ):
            missing = _stream_events(client, {"question": "What is a stroke?"})
        with patch(
            "medical_rag.pipeline.StrokeRAG.ask_stream", side_effect=RuntimeError("backend down")
        ):
            broken = _stream_events(client, {"question": "What is a stroke?"})
        with patch(
            "medical_rag.pipeline.StrokeRAG.ask_stream", side_effect=TimeoutError("internal:6333")
        ):
            crashed = _stream_events(client, {"question": "What is a stroke?"})

    assert missing == [{"type": "error", "status": 409, "detail": "no index"}]
    assert broken == [{"type": "error", "status": 400, "detail": "backend down"}]
    # An unexpected failure must not leak its detail to the patient view.
    assert crashed[0]["status"] == 500
    assert "internal:6333" not in crashed[0]["detail"]
    messages = [record.getMessage() for record in caplog.records]
    assert any("Ask stream rejected" in m and "no index" in m for m in messages)
    assert any("Ask stream failed" in m and "backend down" in m for m in messages)
    assert any("Unhandled error on POST /ask/stream" in m and "internal:6333" in m for m in messages)
