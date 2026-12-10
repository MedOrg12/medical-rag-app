# Changelog

All notable changes to this project are documented here.

This project follows Semantic Versioning for the application release number:

- `MAJOR`: incompatible API, index, or deployment changes.
- `MINOR`: new features or meaningful behavior improvements.
- `PATCH`: bug fixes, documentation updates, and compatible maintenance.

## [Unreleased]

### Added

- Optional sign-in on the patient view: a "Sign in" button at the bottom of the chat sidebar, replaced by the Clerk account button once signed in. Asking questions still needs no account, and chat history stays in the browser.
- Streamed answers in the patient view. `POST /ask/stream` returns the same payload as `/ask` over Server-Sent Events, emitting text as the model writes it and closing with the full payload and citations, so an answer starts appearing in well under a second instead of after the whole generation completes. Ollama and OpenAI-compatible API backends stream natively; backends that cannot stream send the answer as a single event.
- Clerk sign-in for the developer workbench. `/dev` and its API (`/health`, `/sources`, `/library`, `/library/documents`, `/ingest`, `/eval/*`) need a signed-in user with `"admin": true` in their Clerk public metadata; the patient view and `/ask` stay public. Configure with `CLERK_PUBLISHABLE_KEY` and `CLERK_SECRET_KEY`.
- Library metadata editor and API for document type, population/topic tags, jurisdiction, publication date, version, lifecycle status, replacement links, and contextual source disagreements; optimistic revisions and atomic cross-process writes protect edits.
- Pre-retrieval curation filters for JSON vector/BM25 and Qdrant search, with superseded/withdrawn sources excluded by default and explicit clinician-only historical access.
- Curation labels and curator-recorded disagreement comparisons in source evidence, including missing-counterpart warnings.
- Full indexed passages, bibliography fields, page ranges, original-PDF page links, citation-ID warnings, and an optional reloadable source catalog in both answer views.
- Safe original-PDF endpoint backed by indexed chunk lookup for JSON and Qdrant, restricted to the configured corpus root.
- Statement-level source-review worksheets and clinician-section checks in controlled answer evaluations.
- Browser evaluation dashboard for running the RAG eval suite from the UI.
- Redesigned frontend workbench with corpus controls, source search, chat history, citation evidence, health indicators, and integrated eval controls.
- Opt-in OpenAI-compatible API backends for generation and embeddings via `RAG_GENERATION_BACKEND=api` and `RAG_EMBEDDING_BACKEND=api`.
- `/eval/questions` and `/eval/run` API endpoints for evaluation metadata and execution.
- Package-level eval suite data under `medical_rag/eval_data.json`.
- Health metadata for active embedding model, Ollama/API availability, and embedding fallback state.
- Controlled answer-generation evaluation cases and a CLI (`python -m medical_rag.answer_evaluation`) with fixed evidence and review rubrics for synthesis, partial support, and unsupported questions.
- Qdrant vector store backend (`RAG_VECTOR_STORE=qdrant`) with idempotent upserts into an existing collection, stale-point cleanup, and vector-config validation.
- Slurm ingestion job (`scripts/slurm_ingest_qdrant.sbatch`) that embeds on a GPU node with sentence-transformers and writes to Qdrant over an SSH tunnel, with GPU and timing diagnostics.
- Standalone GPU embedding service (`embedder` compose profile) and a `remote` embedding backend so the API host never loads torch.
- `RAG_QDRANT_TIMEOUT_SECONDS`, `QDRANT_DATA_DIR`, and `QDRANT_WAL_CAPACITY_MB` for slow-disk Qdrant hosts.
- `RAG_QDRANT_PREFER_GRPC` and `RAG_QDRANT_GRPC_PORT` to talk to Qdrant over gRPC; the Slurm job opens a gRPC tunnel when enabled, and the compose `qdrant` service publishes port `6334`.
- Plain-text logging of request failures, backend fallbacks, API retries and skipped files under the `medical_rag` logger, with the level set by `RAG_LOG_LEVEL`. Log lines include the exception cause chain, and Ollama errors name the underlying network reason (timeout, connection refused, name resolution). Previously these were swallowed or only surfaced in the response body.

### Fixed

- Duplicate sidebar menu button in the patient view: the topbar toggle and the sidebar's own close button were both on screen while the sidebar was open.

### Removed

- The JSON embedding cache (`RAG_EMBEDDING_CACHE_PATH`, `.rag/embedding_cache.json`). It was rewritten in full on every cache miss, including every user question on query-only hosts, and could not hold a corpus of thousands of PDFs. Vector reuse now comes from the vector store itself.

### Changed

- `citations` contains only passages referenced in the answer; uncited results move to `retrieved_evidence`, preserving original numbering. Corpus retrieval evaluation uses both groups.
- Clinician prompts request Bottom Line, Supporting Evidence, and Applicability and Limitations; excerpt-only clinician fallbacks use the same sections without implying generated clinical synthesis.
- API and Ollama prompts now explicitly synthesize evidence across sources and handle fully supported, partially supported, and unsupported questions without inventing missing recommendations.
- No-evidence answers now state the retrieval limitation naturally instead of suggesting index repairs to patients.
- Query embeddings no longer load or rewrite the disk-backed ingestion cache. Sparse vector scoring, partial top-k selection, precomputed BM25 lengths/IDF, and direct chunk lookups reduce search overhead without changing the index format.
- Answers now include retrieval, reranking, index-load, and generation timings, shown in the developer Playground.
- Reorganized the developer workbench into Playground, Documents, Evaluations, and System views, with paginated document search, indexing status recovery, inspectable evaluation failures, and JSON exports.
- The default frontend is now a patient-focused question-and-answer view with expandable sources, readable answers, and retry/copy actions. Technical controls and the evaluation dashboard are retained at `/dev`.
- Added a lightweight `/status` endpoint for patient-facing index availability checks.
- Docker and `.env.example` now default `RAG_EMBEDDING_BACKEND` to `auto`.
- Auto embeddings now use Ollama only when the configured embedding model is installed; otherwise they fall back to hash embeddings.
- Eval pass/fail now requires in-scope answers to include enough expected answer terms, rather than passing on citation matches alone.
- Corpus discovery now excludes `SOURCES.md` planning/checklist files so they do not appear as medical citations.
- Live pytest evals now require `RUN_LIVE_EVAL=1`, while eval data validation still runs normally.
- `RAG_QDRANT_RECREATE_COLLECTION` now defaults to `false`; ingestion writes into the existing collection.
- Ingestion now streams chunks to the vector store in `RAG_EMBED_BATCH_SIZE` batches and reuses vectors already stored for unchanged chunks (same id, text, and model) instead of re-embedding them. The report includes `chunks_embedded` and `chunks_reused`.
- The Slurm job keeps its scratch directory on shared storage (`$PROJECT_DIR/.rag-slurm`) instead of `SLURM_TMPDIR`, so the manifest and extracted-text cache survive between jobs.
- `/sources` on the Qdrant backend counts chunks per source with a facet on an indexed `metadata.source_id` in one request, instead of scrolling every chunk's metadata, which took over 20 seconds at ~275k chunks and timed out after large ingests. It now returns only `source_id` and `chunks` for Qdrant (no `title`, `source_path`, or `pages`). Ingestion creates the index, and the first `/sources` call creates it on a collection built before this change.
- The UI's source list shows ten sources per page, with previous/next controls, instead of one long scroll; search filters across all sources.
- `/sources` reports vector-store failures as a 503 with a JSON `detail`, unhandled server errors return a JSON 500 instead of plain text, and the UI shows the HTTP status when a response is not JSON (for example a proxy timeout page) instead of a `JSON.parse` error.
- `/health` reports `active_embedding_model` as `null` with an `embedding_model_error` when the embedding service is unreachable, and `index_exists` as `null` with a `vector_store_error` when Qdrant is unreachable, instead of failing.
- An unreachable Qdrant is now reported as an error rather than as a missing collection, so container startup no longer launches a full ingestion when the vector store is down.
- `RAG_AUTO_INGEST_ON_STARTUP` is configurable in compose for query-only hosts.
- Qdrant ingestion writes each batch on a background thread with `wait=False` while the next batch is embedded, waits on every eighth upsert and the final one to bound Qdrant's apply backlog, and checks the collection's point count, failing the run if any asynchronous write did not land. `index_write_seconds` now reports only write time not hidden behind embedding.
- Qdrant ingestion upserts through a client that skips qdrant-client's local-inference scan, which walked every float of every point in Python on the ingesting machine before each request.
- Qdrant ingestion pauses HNSW indexing once a run writes enough to cross the collection's indexing threshold, and restores it afterwards, including after a failed run or one that was killed mid-load. Small incremental runs leave the config alone.
- Qdrant ingestion skips the per-batch reuse lookup when it created the collection itself.
- The Slurm job defaults `RAG_EMBED_BATCH_SIZE` to `256` to cut Qdrant round trips through the tunnel.
- Qdrant upserts are sized by `RAG_QDRANT_BATCH_SIZE` (now default `1024`) independently of the embedding batch, and split to stay under the new `RAG_QDRANT_MAX_REQUEST_MB` (default `32`, Qdrant's REST request limit).
- The ingestion report's new `vector_store` section splits vector-store time into phases that add up to its wall time, including the reuse lookups (`reuse_lookup_seconds` in `timings`), and records background upsert time and request counts.
- `scripts/bench_ingest.py` and `scripts/bench_ingest_job.sbatch` benchmark ingestion across commits on Slurm with fresh collections, an idle-Qdrant check, and Qdrant telemetry per job.
- The Slurm job no longer passes `--force`, so PDFs with cached extracted text are not re-parsed; set `RAG_INGEST_FORCE=true` to re-parse everything. A run with `RAG_QDRANT_RECREATE_COLLECTION=true` now rebuilds the collection even when no file changed.
- Ingestion hashes files during discovery on `RAG_PDF_WORKERS` threads and chunks documents on `RAG_PDF_WORKERS` processes; Qdrant points are built on the upsert thread, and the stale-point scan is skipped for a collection the run created. The resulting collection is unchanged.
- The ingestion manifest is read with one query and written in one transaction per step, instead of opening a connection and committing per file, which was slow with the manifest on shared storage. `manifest_seconds` in the report covers all manifest work.
- PDF extraction and chunking stream into embedding: documents are parsed and chunked on `RAG_PDF_WORKERS` processes, a bounded window ahead, while earlier ones are embedded, instead of parsing the whole corpus first. The report's `extraction_seconds` and `chunking_seconds` are replaced by `source_wait_seconds` (time embedding waited on them) and the per-worker totals `extraction_worker_seconds` and `chunking_worker_seconds`.

## [0.1.0] - 2026-08-10

Initial release of the refactored Stroke Medical RAG application.

### Added

- FastAPI backend with `/health`, `/ingest`, `/ingest/status`, `/ask`, and `/sources`.
- Minimal browser UI for ingestion, source inspection, patient/clinician answer modes, and questions.
- CLI entry points for corpus ingestion and asking questions.
- Stroke-focused RAG pipeline with page-aware chunking, stable chunk IDs, hybrid retrieval, lexical reranking, and citation metadata.
- Improved PDF parsing with block-aware extraction, column handling, header/footer cleanup, table text handling, and scanned-page detection.
- Incremental ingestion for larger PDF collections using a SQLite manifest, extracted-text cache, and embedding cache.
- Hash-based local embeddings for zero-service startup.
- Optional Ollama generation and Ollama embeddings.
- Patient and clinician answer modes.
- Docker and Docker Compose support, including optional Ollama service profile.
- Ingestion benchmark script and regression tests for chunking, parsing, ingestion, retrieval, generation fallback, and vector store behavior.

### Changed

- Archived previous unused implementation under `old_code/`.
- Docker startup reuses existing indexes when compatible and rebuilds when the embedding model changes.
- Docker Ollama configuration supports host Ollama through `host.docker.internal` or a Compose-managed Ollama service.

### Safety

- Answers include a literature-review and clinical-education safety notice.
- Generation prompts instruct the model to use retrieved passages only and to avoid unsupported clinical claims.

### Known Limitations

- The default hash embedding backend is convenient but weaker than semantic embeddings for nuanced medical questions.
- The JSON vector index works for the current baseline, but a real vector database will be needed for larger production corpora.
- OCR is not yet implemented for scanned PDFs; scanned pages are detected and reported.
- Medical answer quality is limited by the indexed PDF corpus.

[Unreleased]: https://github.com/MedOrg12/medical-rag-app/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/MedOrg12/medical-rag-app/releases/tag/v0.1.0
