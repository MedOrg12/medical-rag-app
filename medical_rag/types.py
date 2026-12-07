from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class PageText:
    source_id: str
    source_path: str
    title: str
    page_number: int | None
    text: str
    hierarchy: list[str] | None = None
    layout_hints: dict[str, Any] | None = None


@dataclass(frozen=True)
class Chunk:
    id: str
    text: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class SearchResult:
    chunk: Chunk
    score: float
    rank: int


@dataclass(frozen=True)
class Citation:
    id: int
    source: str
    page: int | None
    chunk_id: str
    score: float
    excerpt: str
    title: str | None = None
    publisher: str | None = None
    publication_year: int | None = None
    section: str | None = None
    page_end: int | None = None
    text: str = ""
    document_url: str | None = None
    document_type: str = "unclassified"
    status: str = "unreviewed"
    populations: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    jurisdiction: str | None = None
    publication_date: str | None = None
    document_version: str | None = None
    superseded_by: str | None = None
    review_notes: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class IngestionReport:
    source_path: str
    documents: int
    pages: int
    chunks: int
    index_path: str
    embedding_model: str
    files_discovered: int = 0
    files_changed: int = 0
    files_processed: int = 0
    files_from_cache: int = 0
    files_failed: int = 0
    duplicate_files: int = 0
    deleted_files: int = 0
    scanned_pages: int = 0
    chunks_embedded: int = 0
    chunks_reused: int = 0
    skipped_unchanged: bool = False
    manifest_path: str | None = None
    extraction_cache_dir: str | None = None
    timings: dict[str, float] | None = None
    # Detailed vector-store phase timings and counters (IngestStats), for benchmarking.
    vector_store: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AnswerPiece:
    """One streamed fragment of a generated answer."""

    text: str
    # A backend that fails partway through leaves text already shown to the reader. The
    # fallback answer that replaces it sets this so callers discard what came before
    # instead of appending a second answer to half of the first one.
    replaces_previous: bool = False


@dataclass(frozen=True)
class RagAnswer:
    question: str
    answer: str
    citations: list[Citation]
    retrieval_model: str
    generation_model: str
    answer_mode: str
    safety_notice: str
    retrieval_mode: str = "vector"
    fallback_embedding: bool = False
    timings: dict[str, float] = field(default_factory=dict)
    retrieved_evidence: list[Citation] = field(default_factory=list)
    citation_validation: dict[str, Any] = field(default_factory=dict)
    library_scope: dict[str, Any] = field(default_factory=dict)
    evidence_conflicts: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["citations"] = [citation.to_dict() for citation in self.citations]
        return payload


@dataclass(frozen=True)
class AnswerComplete:
    """Closes a streamed answer with the same payload the blocking endpoint returns."""

    answer: RagAnswer


# Citations are resolved against the finished answer text, so a streamed response is a run
# of pieces followed by exactly one AnswerComplete carrying the authoritative payload.
AnswerEvent = AnswerPiece | AnswerComplete
