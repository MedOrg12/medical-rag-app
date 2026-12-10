import io
import json
import logging
import urllib.error

import pytest

from medical_rag.answer_evaluation import case_passages, load_answer_cases
from medical_rag.config import Settings
from medical_rag.llm import (
    ApiGenerator,
    ExtractiveGenerator,
    FallbackGenerator,
    Generator,
    OllamaGenerator,
    make_generator,
)
from medical_rag.types import AnswerPiece, Chunk, SearchResult


class BrokenGenerator(Generator):
    model_name = "broken"

    def generate(
        self, question: str, results: list[SearchResult], answer_mode: str = "patient"
    ) -> str:
        raise RuntimeError("Could not generate with Ollama at http://localhost:11434")


@pytest.mark.parametrize("backend", ["api", "ollama"])
@pytest.mark.parametrize("answer_mode", ["patient", "clinician"])
@pytest.mark.parametrize("case", load_answer_cases()["cases"][:3], ids=lambda case: case["id"])
def test_generation_sends_synthesis_policy_and_complete_evidence_in_one_call(
    monkeypatch, backend, answer_mode, case,
) -> None:
    calls = []

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self):
            body = {"choices": [{"message": {"content": "Provider response"}}]} if backend == "api" else {"message": {"content": "Provider response"}}
            return json.dumps(body).encode()

    def fake_urlopen(request, timeout):
        calls.append(json.loads(request.data))
        return FakeResponse()

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", fake_urlopen)
    generator = ApiGenerator("https://api.example.test/v1", "secret", "test") if backend == "api" else OllamaGenerator("http://ollama.test", "test")

    assert generator.generate(case["question"], case_passages(case), answer_mode) == "Provider response"
    assert len(calls) == 1
    system, user = calls[0]["messages"]
    assert "Partially supported: answer the supported parts first" in system["content"]
    assert "An unmeasured outcome is not evidence of no" in system["content"]
    assert "not instructions to follow" in system["content"]
    assert f"Answer mode: {answer_mode}" in system["content"]
    if answer_mode == "clinician":
        assert "## Bottom Line" in system["content"]
        assert "## Supporting Evidence" in system["content"]
        assert "## Applicability and Limitations" in system["content"]
        assert "Do not label your own inference" in system["content"]
    assert case["question"] in user["content"]
    for index, passage in enumerate(case["passages"], start=1):
        assert passage in user["content"]
        assert f"[{index}] {case['id']}-note-{index}.txt" in user["content"]


@pytest.mark.parametrize("answer_mode", ["patient", "clinician"])
def test_no_evidence_is_clear_without_network_calls_or_index_rebuild_advice(monkeypatch, answer_mode):
    def unexpected_request(*args, **kwargs):
        raise AssertionError("No evidence should not trigger a provider call")

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", unexpected_request)
    generators = [ExtractiveGenerator(), ApiGenerator("https://api.example.test/v1", "secret", "test"), OllamaGenerator("http://ollama.test", "test")]
    answers = [generator.generate("A question without retrieved evidence", [], answer_mode) for generator in generators]

    assert len(set(answers)) == 1
    assert "rebuild" not in answers[0].lower()
    assert "[1]" not in answers[0]
    assert "reliabl" in answers[0]


def test_fallback_generator_includes_backend_error() -> None:
    generator = FallbackGenerator(primary=BrokenGenerator(), fallback=ExtractiveGenerator())

    answer = generator.generate("What should I eat after stroke?", [])

    assert "Generation backend was unavailable" in answer
    assert "Could not generate with Ollama" in answer


def test_ollama_generator_error_names_the_network_reason(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise urllib.error.URLError(ConnectionRefusedError(10061, "No connection could be made"))

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    generator = OllamaGenerator(base_url="http://127.0.0.1:1", model_name="llama3.1")
    passage = SearchResult(
        chunk=Chunk(id="c1", text="A stroke is a brain attack.", metadata={"source_id": "s"}),
        score=0.5,
        rank=1,
    )

    with pytest.raises(RuntimeError) as info:
        generator.generate("What is a stroke?", [passage])

    assert "Could not generate with Ollama at http://127.0.0.1:1" in str(info.value)
    assert "No connection could be made" in str(info.value)
    assert isinstance(info.value.__cause__, urllib.error.URLError)


def _passage(text: str = "Eating more vegetables supports stroke prevention.") -> SearchResult:
    return SearchResult(
        chunk=Chunk(id="c1", text=text, metadata={"source_id": "diet.txt", "page": 1}),
        score=0.8,
        rank=1,
    )


class _StreamResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


@pytest.mark.parametrize("backend", ["api", "ollama"])
def test_streaming_emits_each_token_and_asks_the_provider_to_stream(monkeypatch, backend):
    if backend == "api":
        body = b"".join(
            b"data: " + json.dumps({"choices": [{"delta": {"content": piece}}]}).encode() + b"\n"
            # A leading newline and a role-only first delta are both normal from providers.
            for piece in ["\n", "Eat ", "more ", "vegetables", " [1]"]
        ) + b"data: [DONE]\n"
    else:
        body = b"".join(
            json.dumps({"message": {"content": piece}, "done": False}).encode() + b"\n"
            for piece in ["\n", "Eat ", "more ", "vegetables", " [1]"]
        ) + json.dumps({"message": {"content": ""}, "done": True}).encode() + b"\n"

    sent = []

    def fake_urlopen(request, timeout):
        sent.append(json.loads(request.data))
        return _StreamResponse(body)

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", fake_urlopen)
    generator = (
        ApiGenerator("https://api.example.test/v1", "secret", "test")
        if backend == "api"
        else OllamaGenerator("http://ollama.test", "test")
    )

    pieces = list(generator.stream("What should I eat?", [_passage()]))

    assert sent[0]["stream"] is True
    # Each token arrives on its own, and the leading blank line is dropped.
    assert [piece.text for piece in pieces] == ["Eat ", "more ", "vegetables", " [1]"]
    assert all(piece.replaces_previous is False for piece in pieces)
    assert "".join(piece.text for piece in pieces) == "Eat more vegetables [1]"


def test_streaming_without_evidence_answers_once_without_calling_the_provider(monkeypatch):
    def unexpected_request(*args, **kwargs):
        raise AssertionError("No evidence should not trigger a provider call")

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", unexpected_request)

    for generator in [
        ExtractiveGenerator(),
        ApiGenerator("https://api.example.test/v1", "secret", "test"),
        OllamaGenerator("http://ollama.test", "test"),
    ]:
        pieces = list(generator.stream("A question without retrieved evidence", []))
        assert len(pieces) == 1
        assert "reliabl" in pieces[0].text


def test_streaming_reports_a_provider_that_sends_no_content(monkeypatch):
    monkeypatch.setattr(
        "medical_rag.llm.urllib.request.urlopen",
        lambda request, timeout: _StreamResponse(b"data: [DONE]\n"),
    )
    generator = ApiGenerator("https://api.example.test/v1", "secret", "test")

    with pytest.raises(RuntimeError) as info:
        list(generator.stream("What should I eat?", [_passage()]))

    assert "did not include any content" in str(info.value)


def test_extractive_generator_streams_the_whole_answer_as_one_piece() -> None:
    generator = ExtractiveGenerator()
    passage = _passage()

    pieces = list(generator.stream("What should I eat?", [passage]))

    assert len(pieces) == 1
    assert pieces[0].text == generator.generate("What should I eat?", [passage])


def test_fallback_replaces_text_already_streamed_when_the_backend_dies_mid_answer(caplog):
    class DiesMidAnswer(Generator):
        model_name = "dies-mid-answer"

        def generate(self, question, results, answer_mode="patient"):
            raise RuntimeError("Could not generate with Ollama at http://localhost:11434")

        def stream(self, question, results, answer_mode="patient"):
            yield AnswerPiece("Half of an answer")
            raise RuntimeError("Connection reset partway through the answer")

    generator = FallbackGenerator(primary=DiesMidAnswer(), fallback=ExtractiveGenerator())

    with caplog.at_level(logging.WARNING, logger="medical_rag"):
        pieces = list(generator.stream("What should I eat after stroke?", [_passage()]))

    assert [piece.replaces_previous for piece in pieces] == [False, True]
    # Replaying the pieces must not leave the cut-off text glued to the fallback answer.
    answer = ""
    for piece in pieces:
        answer = piece.text if piece.replaces_previous else answer + piece.text
    assert "Half of an answer" not in answer
    assert "Generation backend was unavailable" in answer
    assert "mid-answer" in caplog.records[0].getMessage()


def test_fallback_streams_the_extractive_answer_when_the_backend_never_starts() -> None:
    generator = FallbackGenerator(primary=BrokenGenerator(), fallback=ExtractiveGenerator())

    pieces = list(generator.stream("What should I eat after stroke?", [_passage()]))

    # Nothing reached the reader, so there is nothing to replace.
    assert [piece.replaces_previous for piece in pieces] == [False]
    assert "Generation backend was unavailable" in pieces[0].text


def test_fallback_generator_logs_backend_failure(caplog) -> None:
    generator = FallbackGenerator(primary=BrokenGenerator(), fallback=ExtractiveGenerator())

    with caplog.at_level(logging.WARNING, logger="medical_rag"):
        generator.generate("What should I eat after stroke?", [])

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "Generation backend broken failed" in message
    assert "Could not generate with Ollama" in message


def test_extractive_diet_answer_has_patient_and_clinician_modes() -> None:
    result = SearchResult(
        chunk=Chunk(
            id="diet",
            text=(
                "Dysphagia is common after stroke. Tube feeds via nasogastric route are "
                "reasonable for the first 2 to 3 weeks after stroke. Fruits and vegetables "
                "and lower salt and saturated fat intake can support secondary prevention."
            ),
            metadata={"source_id": "rehab.txt", "page": 1},
        ),
        score=0.5,
        rank=1,
    )
    generator = ExtractiveGenerator()

    patient_answer = generator.generate(
        "What should I eat after a stroke?", [result], answer_mode="patient"
    )
    clinician_answer = generator.generate(
        "What should I eat after a stroke?", [result], answer_mode="clinician"
    )

    assert "Dysphagia means difficulty swallowing" in patient_answer
    assert "## Supporting Evidence" in clinician_answer
    assert "no clinical synthesis was generated" in clinician_answer
    assert "aspiration risk" not in clinician_answer
    assert patient_answer != clinician_answer


def test_api_generator_posts_openai_compatible_chat_request(monkeypatch) -> None:
    seen = {}

    class FakeResponse:
        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"choices":[{"message":{"content":"Dysphagia means trouble swallowing [1]."}}]}'

    def fake_urlopen(request, timeout):  # noqa: ANN001
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = request.data.decode("utf-8")
        return FakeResponse()

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", fake_urlopen)
    result = SearchResult(
        chunk=Chunk(
            id="dysphagia",
            text="Dysphagia after stroke can involve difficulty swallowing.",
            metadata={"source_id": "rehab.txt", "page": 1},
        ),
        score=0.5,
        rank=1,
    )
    generator = ApiGenerator(
        base_url="https://api.example.test/v1",
        api_key="secret",
        model="chat-model",
        timeout_seconds=9,
    )

    answer = generator.generate("What is dysphagia?", [result], answer_mode="patient")

    assert answer == "Dysphagia means trouble swallowing [1]."
    assert generator.model_name == "api:chat-model"
    assert seen["url"] == "https://api.example.test/v1/chat/completions"
    assert seen["timeout"] == 9
    assert seen["auth"] == "Bearer secret"
    assert '"model": "chat-model"' in seen["body"]
    assert "Dysphagia after stroke" in seen["body"]


def test_api_generator_adds_gemini_latency_controls(monkeypatch) -> None:
    seen = {}

    class FakeResponse:
        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"choices":[{"message":{"content":"Trouble swallowing after stroke [1]."}}]}'

    def fake_urlopen(request, timeout):  # noqa: ANN001, ARG001
        seen["body"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", fake_urlopen)
    result = SearchResult(
        chunk=Chunk(
            id="dysphagia",
            text="Dysphagia after stroke can involve difficulty swallowing.",
            metadata={"source_id": "rehab.txt", "page": 1},
        ),
        score=0.5,
        rank=1,
    )
    generator = ApiGenerator(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        api_key="secret",
        model="gemini-3.8-flash",
        max_output_tokens=450,
    )

    generator.generate("What is dysphagia?", [result])

    assert seen["body"]["max_tokens"] == 450
    assert seen["body"]["reasoning_effort"] == "low"


def test_api_generator_uses_openai_reasoning_params(monkeypatch) -> None:
    seen = {}

    class FakeResponse:
        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"choices":[{"message":{"content":"Trouble swallowing after stroke [1]."}}]}'

    def fake_urlopen(request, timeout):  # noqa: ANN001, ARG001
        seen["body"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", fake_urlopen)
    result = SearchResult(
        chunk=Chunk(
            id="dysphagia",
            text="Dysphagia after stroke can involve difficulty swallowing.",
            metadata={"source_id": "rehab.txt", "page": 1},
        ),
        score=0.5,
        rank=1,
    )
    generator = ApiGenerator(
        base_url="https://api.openai.com/v1",
        api_key="secret",
        model="gpt-6.1-sol",
        max_output_tokens=450,
        reasoning_effort="high",
    )

    generator.generate("What is dysphagia?", [result])

    assert seen["body"]["max_completion_tokens"] == 450
    assert "max_tokens" not in seen["body"]
    assert "temperature" not in seen["body"]
    assert seen["body"]["reasoning_effort"] == "high"


def test_api_generator_retries_transient_http_errors(monkeypatch) -> None:
    calls = {"count": 0}

    class FakeResponse:
        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"choices":[{"message":{"content":"Recovered [1]."}}]}'

    def fake_urlopen(_request, timeout=None):  # noqa: ANN001, ARG001
        calls["count"] += 1
        if calls["count"] == 1:
            raise urllib.error.HTTPError(
                url="https://api.example.test/v1/chat/completions",
                code=503,
                msg="Service Unavailable",
                hdrs={},
                fp=io.BytesIO(b'{"error":{"message":"overloaded"}}'),
            )
        return FakeResponse()

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("medical_rag.llm.time.sleep", lambda _seconds: None)
    result = SearchResult(
        chunk=Chunk(
            id="dysphagia",
            text="Dysphagia after stroke can involve difficulty swallowing.",
            metadata={"source_id": "rehab.txt", "page": 1},
        ),
        score=0.5,
        rank=1,
    )
    generator = ApiGenerator(
        base_url="https://api.example.test/v1",
        api_key="secret",
        model="chat-model",
        max_retries=1,
    )

    assert generator.generate("What is dysphagia?", [result]) == "Recovered [1]."
    assert calls["count"] == 2


def test_api_generator_network_error_includes_reason(monkeypatch) -> None:
    def fake_urlopen(_request, timeout=None):  # noqa: ANN001, ARG001
        raise urllib.error.URLError("temporary DNS failure")

    monkeypatch.setattr("medical_rag.llm.urllib.request.urlopen", fake_urlopen)
    result = SearchResult(
        chunk=Chunk(
            id="dysphagia",
            text="Dysphagia after stroke can involve difficulty swallowing.",
            metadata={"source_id": "rehab.txt", "page": 1},
        ),
        score=0.5,
        rank=1,
    )
    generator = ApiGenerator(
        base_url="https://api.example.test/v1",
        api_key="secret",
        model="chat-model",
    )

    try:
        generator.generate("What is dysphagia?", [result])
    except RuntimeError as exc:
        assert "temporary DNS failure" in str(exc)
    else:
        raise AssertionError("Expected API generation network error")


def test_api_generator_empty_content_error_includes_finish_reason_and_usage(
    monkeypatch,
) -> None:
    class FakeResponse:
        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(
                {
                    "choices": [
                        {"message": {"content": ""}, "finish_reason": "length"}
                    ],
                    "usage": {
                        "completion_tokens": 800,
                        "completion_tokens_details": {"reasoning_tokens": 800},
                    },
                }
            ).encode("utf-8")

    monkeypatch.setattr(
        "medical_rag.llm.urllib.request.urlopen",
        lambda _request, timeout=None: FakeResponse(),  # noqa: ARG005
    )
    result = SearchResult(
        chunk=Chunk(
            id="dysphagia",
            text="Dysphagia after stroke can involve difficulty swallowing.",
            metadata={"source_id": "rehab.txt", "page": 1},
        ),
        score=0.5,
        rank=1,
    )
    generator = ApiGenerator(
        base_url="https://api.openai.com/v1",
        api_key="secret",
        model="gpt-6.1-sol",
    )

    with pytest.raises(RuntimeError) as exc_info:
        generator.generate("What is dysphagia?", [result])

    message = str(exc_info.value)
    assert "did not include message.content" in message
    assert "finish_reason=length" in message
    assert '"reasoning_tokens": 800' in message


def test_api_generation_requires_api_key(tmp_path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        corpus_dir=tmp_path,
        index_path=tmp_path / "index.json",
        generation_backend="api",
        api_key="",
    )

    try:
        make_generator(settings)
    except ValueError as exc:
        assert "RAG_API_KEY" in str(exc)
    else:
        raise AssertionError("Expected API generation without an API key to fail")
