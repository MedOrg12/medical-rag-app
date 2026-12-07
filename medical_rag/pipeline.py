from __future__ import annotations

import itertools
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from medical_rag.chunking import chunk_pages
from medical_rag.config import Settings
from medical_rag.curation import (
    DocumentMetadata,
    LibraryFilters,
    SourceCatalog,
    retrieval_scope,
    source_disagreements,
)
from medical_rag.documents import load_documents
from medical_rag.embeddings import EmbeddingModel, make_embedding_model
from medical_rag.evidence import document_path, make_citation, partition_evidence
from medical_rag.ingestion import (
    ChunkedDocument,
    IngestionOptions,
    ManifestStore,
    discover_source_files,
    iter_chunked_documents,
)
from medical_rag.llm import SAFETY_NOTICE, Generator, make_generator
from medical_rag.relevance import expand_query_for_retrieval, filter_results_for_question
from medical_rag.reranker import Reranker, make_reranker
from medical_rag.types import (
    AnswerComplete,
    AnswerEvent,
    Chunk,
    IngestionReport,
    RagAnswer,
    SearchResult,
)
from medical_rag.vector_store import (
    IngestStats,
    VectorStoreBackend,
    ingest_vector_store,
    load_vector_store,
    vector_store_exists,
)


@dataclass(frozen=True)
class _Retrieval:
    """Everything retrieval established about a question, before any text is generated.

    Shared by the blocking and streaming paths so they cannot drift apart. `timings` is
    filled in further as generation proceeds, so it stays mutable.
    """

    question: str
    mode: str
    results: list[SearchResult]
    scope: LibraryFilters
    catalog_revision: str
    disagreements: list[dict[str, Any]]
    retrieval_mode: str
    started: float
    timings: dict[str, float] = field(default_factory=dict)


class StrokeRAG:
    def __init__(
        self,
        settings: Settings | None = None,
        embedding_model: EmbeddingModel | None = None,
        generator: Generator | None = None,
    ) -> None:
        self.settings = settings or Settings.from_env()
        if embedding_model is not None:
            self.embedding_model = embedding_model
            self._fallback_embedding = False
        else:
            self.embedding_model, self._fallback_embedding = make_embedding_model(self.settings)
        self.generator = generator or make_generator(self.settings)
        self._reranker: Reranker = make_reranker(self.settings)
        self._store: VectorStoreBackend | None = None
        self._catalog = SourceCatalog(self.settings.source_catalog_path or self.settings.root_dir / "source_catalog.json")

    def ingest(
        self,
        source_path: Path | None = None,
        force: bool = False,
        resume: bool = True,
        failed_only: bool = False,
        ocr_scanned: bool = False,
        pdf_workers: int | None = None,
    ) -> IngestionReport:
        source = (source_path or self.settings.corpus_dir).expanduser().resolve()
        if self.settings.manifest_path is not None and self.settings.extraction_cache_dir is not None:
            return self._ingest_incremental(
                source=source,
                force=force,
                resume=resume,
                failed_only=failed_only,
                ocr_scanned=ocr_scanned,
                pdf_workers=pdf_workers,
            )

        pages = load_documents(source)
        if not pages:
            raise ValueError(f"No supported text was found under {source}")

        chunks = chunk_pages(
            pages,
            chunk_size_chars=self.settings.chunk_size_chars,
            chunk_overlap_chars=self.settings.chunk_overlap_chars,
        )
        if not chunks:
            raise ValueError(f"No chunks could be created from {source}")

        store, stats = ingest_vector_store(self.settings, chunks, self.embedding_model)
        self._store = store

        return IngestionReport(
            source_path=str(source),
            documents=len({page.source_id for page in pages}),
            pages=len(pages),
            chunks=len(chunks),
            index_path=str(self.settings.index_path),
            embedding_model=self.embedding_model.name,
            chunks_embedded=stats.chunks_embedded,
            chunks_reused=stats.chunks_reused,
            timings={
                "reuse_lookup_seconds": round(stats.lookup_seconds, 4),
                "embedding_seconds": round(stats.embedding_seconds, 4),
                "index_write_seconds": round(stats.write_seconds, 4),
            },
            vector_store=_vector_store_stats(stats),
        )

    def _ingest_incremental(
        self,
        source: Path,
        force: bool,
        resume: bool,
        failed_only: bool,
        ocr_scanned: bool,
        pdf_workers: int | None,
    ) -> IngestionReport:
        assert self.settings.manifest_path is not None
        assert self.settings.extraction_cache_dir is not None

        timings: dict[str, float] = {}
        started = time.perf_counter()
        workers = pdf_workers or self.settings.pdf_workers
        files = discover_source_files(source, workers=workers)
        timings["discovery_seconds"] = round(time.perf_counter() - started, 4)

        if not files:
            raise ValueError(f"No supported source files were found under {source}")

        manifest_start = time.perf_counter()
        manifest = ManifestStore(self.settings.manifest_path)
        current_paths = {str(file.path) for file in files}
        deleted_paths = manifest.deleted_paths(current_paths)
        manifest.mark_deleted(deleted_paths)

        manifest.mark_duplicates([file for file in files if file.duplicate_of])

        unique_files = [file for file in files if not file.duplicate_of]
        changed_files = manifest.changed_files(
            unique_files,
            chunk_size_chars=self.settings.chunk_size_chars,
            chunk_overlap_chars=self.settings.chunk_overlap_chars,
            embedding_model=self.embedding_model.name,
            force=force or not resume,
            failed_only=failed_only,
        )
        # Manifest time before extraction; the updates after indexing are added below.
        manifest_seconds = time.perf_counter() - manifest_start

        # A requested collection rebuild must reach the vector store even when no file changed.
        rebuild_requested = (
            self.settings.vector_store_backend == "qdrant" and self.settings.qdrant_recreate_collection
        )
        if (
            not changed_files
            and not deleted_paths
            and not rebuild_requested
            and vector_store_exists(self.settings)
        ):
            store = load_vector_store(self.settings)
            timings["manifest_seconds"] = round(manifest_seconds, 4)
            total_seconds = round(time.perf_counter() - started, 4)
            timings["total_seconds"] = total_seconds
            return IngestionReport(
                source_path=str(source),
                documents=len(unique_files),
                pages=0,
                chunks=store.chunk_count(),
                index_path=str(self.settings.index_path),
                embedding_model=self.embedding_model.name,
                files_discovered=len(files),
                files_changed=0,
                files_processed=0,
                files_from_cache=0,
                files_failed=0,
                duplicate_files=len(files) - len(unique_files),
                deleted_files=len(deleted_paths),
                skipped_unchanged=True,
                manifest_path=str(self.settings.manifest_path),
                extraction_cache_dir=str(self.settings.extraction_cache_dir),
                timings=timings,
            )

        documents: list[ChunkedDocument] = []
        chunk_counts: dict[str, int] = {}
        failures: dict[str, str] = {}

        def chunk_stream() -> Iterator[Chunk]:
            """Chunks in document order as extraction finishes, so embedding overlaps it.
            Records each document's outcome on the way through."""
            for document in iter_chunked_documents(
                unique_files,
                cache_dir=self.settings.extraction_cache_dir,
                options=IngestionOptions(
                    force=force or not resume,
                    resume=resume,
                    failed_only=failed_only,
                    ocr_scanned=ocr_scanned,
                    pdf_workers=workers,
                ),
                chunk_size_chars=self.settings.chunk_size_chars,
                chunk_overlap_chars=self.settings.chunk_overlap_chars,
            ):
                path = str(document.source.path)
                if document.error is not None:
                    failures[path] = document.error
                    manifest.mark_failed(document.source, document.error)
                    continue
                chunks, document.chunks = document.chunks, []  # the vector store owns them now
                documents.append(document)
                chunk_counts[path] = len(chunks)
                yield from chunks

        chunks = chunk_stream()
        # Wait for the first chunk before touching the vector store: with nothing to ingest,
        # stale-point cleanup would otherwise empty an existing collection.
        first_chunk = next(chunks, None)
        if first_chunk is None:
            if not documents:
                raise ValueError(f"No supported text was extracted from {source}")
            raise ValueError(f"No chunks could be created from {source}")

        store, stats = ingest_vector_store(
            self.settings, itertools.chain([first_chunk], chunks), self.embedding_model
        )
        # Extraction and chunking overlap the vector store; what was not hidden behind it
        # is the time the ingest loop waited on them. The worker totals show the work done.
        timings["source_wait_seconds"] = round(stats.source_wait_seconds, 4)
        timings["extraction_worker_seconds"] = round(sum(d.extraction_seconds for d in documents), 4)
        timings["chunking_worker_seconds"] = round(sum(d.chunking_seconds for d in documents), 4)
        timings["reuse_lookup_seconds"] = round(stats.lookup_seconds, 4)
        timings["embedding_seconds"] = round(stats.embedding_seconds, 4)
        timings["index_write_seconds"] = round(stats.write_seconds, 4)
        self._store = store

        manifest_start = time.perf_counter()
        documents_by_path = {str(document.source.path): document for document in documents}
        indexed = []
        for file in unique_files:
            if str(file.path) in failures:
                continue
            document = documents_by_path.get(str(file.path))
            if document is None:
                continue
            indexed.append((file, document.pages, chunk_counts[str(file.path)], document.scanned_pages))
        manifest.mark_indexed_many(
            indexed,
            chunk_size_chars=self.settings.chunk_size_chars,
            chunk_overlap_chars=self.settings.chunk_overlap_chars,
            embedding_model=self.embedding_model.name,
        )
        manifest_seconds += time.perf_counter() - manifest_start
        timings["manifest_seconds"] = round(manifest_seconds, 4)
        timings["total_seconds"] = round(time.perf_counter() - started, 4)

        return IngestionReport(
            source_path=str(source),
            documents=len(documents),
            pages=sum(document.pages for document in documents),
            chunks=stats.chunks_total,
            index_path=str(self.settings.index_path),
            embedding_model=self.embedding_model.name,
            files_discovered=len(files),
            files_changed=len(changed_files),
            files_processed=len([document for document in documents if not document.from_cache]),
            files_from_cache=len([document for document in documents if document.from_cache]),
            files_failed=len(failures),
            duplicate_files=len(files) - len(unique_files),
            deleted_files=len(deleted_paths),
            scanned_pages=sum(document.scanned_pages for document in documents),
            chunks_embedded=stats.chunks_embedded,
            chunks_reused=stats.chunks_reused,
            skipped_unchanged=False,
            manifest_path=str(self.settings.manifest_path),
            extraction_cache_dir=str(self.settings.extraction_cache_dir),
            timings=timings,
            vector_store=_vector_store_stats(stats),
        )

    def ask(
        self,
        question: str,
        top_k: int | None = None,
        filters: dict[str, str] | None = None,
        answer_mode: str | None = None,
        library_filters: LibraryFilters | dict | None = None,
    ) -> RagAnswer:
        retrieval = self._retrieve(question, top_k, filters, answer_mode, library_filters)
        generation_started = time.perf_counter()
        answer = self.generator.generate(
            retrieval.question, retrieval.results, answer_mode=retrieval.mode
        )
        retrieval.timings["generation_seconds"] = round(
            time.perf_counter() - generation_started, 4
        )
        return self._compose_answer(retrieval, answer)

    def ask_stream(
        self,
        question: str,
        top_k: int | None = None,
        filters: dict[str, str] | None = None,
        answer_mode: str | None = None,
        library_filters: LibraryFilters | dict | None = None,
    ) -> Iterator[AnswerEvent]:
        """Answer a question, emitting the text as the backend produces it.

        Yields each piece of generated text, then one AnswerComplete holding the same
        payload ask() returns. Citations are resolved against the finished text, so they
        can only arrive with that final event.
        """
        retrieval = self._retrieve(question, top_k, filters, answer_mode, library_filters)
        generation_started = time.perf_counter()
        answer = ""
        for piece in self.generator.stream(
            retrieval.question, retrieval.results, answer_mode=retrieval.mode
        ):
            answer = piece.text if piece.replaces_previous else answer + piece.text
            yield piece
        retrieval.timings["generation_seconds"] = round(
            time.perf_counter() - generation_started, 4
        )
        yield AnswerComplete(self._compose_answer(retrieval, answer.strip()))

    def _retrieve(
        self,
        question: str,
        top_k: int | None = None,
        filters: dict[str, str] | None = None,
        answer_mode: str | None = None,
        library_filters: LibraryFilters | dict | None = None,
    ) -> _Retrieval:
        started = time.perf_counter()
        timings: dict[str, float] = {}
        question = question.strip()
        if not question:
            raise ValueError("Question cannot be empty")
        mode = _normalize_answer_mode(answer_mode or self.settings.answer_mode)
        scope = LibraryFilters.model_validate(library_filters or {})
        if scope.include_inactive and mode != "clinician":
            raise ValueError("Historical superseded/withdrawn sources are only available in clinician mode.")
        catalog, catalog_revision = self._catalog.snapshot()
        effective_filters = retrieval_scope(catalog, scope, filters)

        store = self._load_store()
        timings["index_load_seconds"] = round(time.perf_counter() - started, 4)
        limit = top_k or self.settings.top_k
        if limit <= 0:
            raise ValueError("top_k must be greater than zero")

        candidate_limit = min(max(limit * 4, limit), 50)
        retrieval_started = time.perf_counter()
        empty_scope = isinstance(effective_filters.get("source_id"), dict) and effective_filters["source_id"].get("$in") == []
        results = [] if empty_scope else store.search(
            query=expand_query_for_retrieval(question),
            embedding_model=self.embedding_model,
            top_k=candidate_limit,
            filters=effective_filters or None,
        )
        timings["retrieval_seconds"] = round(time.perf_counter() - retrieval_started, 4)
        rerank_started = time.perf_counter()
        results = filter_results_for_question(question, results)
        results = [r for r in results if r.score >= self.settings.min_relevance_score]
        results = self._reranker.rerank(question, results)[:limit]
        results = [self._catalog.enrich(result, catalog) for result in results]
        disagreements = source_disagreements(results, catalog)
        # Curator annotations travel with the affected passage, never as system instructions.
        if disagreements:
            results = [replace(result, chunk=replace(result.chunk, metadata={**result.chunk.metadata,
                "curated_conflicts": [item for item in disagreements if result.chunk.metadata.get("source_id") in (item["source_id"], item["with_source"])]})) for result in results]
        timings["reranking_seconds"] = round(time.perf_counter() - rerank_started, 4)

        return _Retrieval(
            question=question,
            mode=mode,
            results=results,
            scope=scope,
            catalog_revision=catalog_revision,
            disagreements=disagreements,
            retrieval_mode=store.retrieval_mode,
            started=started,
            timings=timings,
        )

    def _compose_answer(self, retrieval: _Retrieval, answer: str) -> RagAnswer:
        results = retrieval.results
        timings = retrieval.timings
        evidence = [make_citation(result, citation_id, self.settings.corpus_dir) for citation_id, result in enumerate(results, 1)]
        citations, retrieved_evidence, citation_validation = partition_evidence(answer, evidence)

        timings["total_seconds"] = round(time.perf_counter() - retrieval.started, 4)

        return RagAnswer(
            question=retrieval.question,
            answer=answer,
            citations=citations,
            retrieval_model=self.embedding_model.name,
            generation_model=self.generator.model_name,
            answer_mode=retrieval.mode,
            safety_notice=SAFETY_NOTICE,
            retrieval_mode=retrieval.retrieval_mode,
            fallback_embedding=self._fallback_embedding,
            timings=timings,
            retrieved_evidence=retrieved_evidence,
            citation_validation=citation_validation,
            library_scope={**retrieval.scope.model_dump(), "catalog_revision": retrieval.catalog_revision, "inactive_excluded": not retrieval.scope.include_inactive,
                "unreviewed_sources_retrieved": len({result.chunk.metadata.get("source_id") for result in results if result.chunk.metadata.get("status", "unreviewed") == "unreviewed"})},
            evidence_conflicts=retrieval.disagreements,
        )

    def library(self) -> dict:
        entries, revision = self._catalog.snapshot()
        documents = []
        for source in self.sources():
            source_id = str(source["source_id"])
            metadata = entries.get(source_id, DocumentMetadata())
            documents.append({
                "source_id": source_id, "title": metadata.title or source.get("title", source_id),
                "chunks": source["chunks"], "pages": source.get("pages"),
                "metadata": metadata.model_dump(mode="json"),
            })
        return {"documents": documents, "revision": revision, "facets": {
            "populations": sorted({tag for doc in documents for tag in doc["metadata"]["populations"]}),
            "topics": sorted({tag for doc in documents for tag in doc["metadata"]["topics"]}),
            "jurisdictions": sorted({doc["metadata"]["jurisdiction"] for doc in documents if doc["metadata"]["jurisdiction"]}),
        }}

    def curate_source(self, source_id: str, metadata: DocumentMetadata, revision: str) -> dict:
        known = {str(source["source_id"]) for source in self.sources()}
        return self._catalog.save(source_id, metadata, revision, known)

    def source_document(self, chunk_id: str) -> Path:
        chunk = self._load_store().get_chunk(chunk_id)
        path = document_path(chunk, self.settings.corpus_dir) if chunk else None
        if path is None:
            raise FileNotFoundError("Original PDF unavailable in the configured corpus.")
        return path

    def sources(self) -> list[dict[str, object]]:
        return self._load_store().source_summaries()

    def index_exists(self) -> bool:
        return vector_store_exists(self.settings)

    def fallback_embedding_used(self) -> bool:
        return self._fallback_embedding

    def _load_store(self) -> VectorStoreBackend:
        if self._store is not None:
            return self._store
        if not vector_store_exists(self.settings):
            if self.settings.vector_store_backend == "qdrant":
                location = (
                    f"Qdrant collection {self.settings.qdrant_collection!r} not found at "
                    f"{self.settings.qdrant_url}"
                )
            else:
                location = f"Vector index not found at {self.settings.index_path}"
            raise FileNotFoundError(f"{location}. Run ingestion first.")
        self._store = load_vector_store(self.settings)
        return self._store


def _vector_store_stats(stats: IngestStats) -> dict[str, float | int]:
    return {
        key: round(value, 4) if isinstance(value, float) else value
        for key, value in asdict(stats).items()
    }


def _normalize_answer_mode(answer_mode: str) -> str:
    mode = answer_mode.strip().lower()
    if mode not in {"patient", "clinician"}:
        raise ValueError("answer_mode must be either 'patient' or 'clinician'")
    return mode
