# Stroke Medical RAG

Clean stroke-focused retrieval-augmented generation system. The previous repository code has been archived under `old_code/`; the usable corpus remains in `pdfs/`.

## What Is Included

- PDF, Markdown, and text ingestion
- Page-aware chunking with stable chunk IDs
- Local deterministic vector retrieval with no external service required
- Optional Ollama, OpenAI-compatible API, sentence-transformers, or remote-service embeddings
- Optional Ollama or OpenAI-compatible API chat generation
- JSON vector index stored at `.rag/index.json`, or a Qdrant collection (`RAG_VECTOR_STORE=qdrant`)
- FastAPI API and a browser RAG workbench
- CLI commands for ingesting and asking questions
- Focused tests for the core RAG path

## Versioning

The current application version is `0.1.0`. See `CHANGELOG.md` for release notes and
`docs/RELEASE_PROCESS.md` for the release checklist.

## Quick Start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python -m medical_rag.cli ingest --source pdfs
python -m medical_rag.cli ask "What are common signs of stroke?"
python app.py
```

Open `http://127.0.0.1:8000` after starting the server.

## Sign-in

Sign-in uses [Clerk](https://clerk.com). Access depends on the endpoint.

| Area | Who can use it |
| --- | --- |
| Patient view (`/`), `/status`, `/ready`, `POST /ask` | Everyone |
| Account history (`GET /chats`, `PUT` and `DELETE /chats/{chat_id}`) | Signed-in users, for their own chats only |
| Developer workbench (`/dev`) and its API: `/health`, `/sources`, `/library`, `/library/documents`, `/ingest`, `/ingest/status`, `/eval/questions`, `/eval/run` | Signed-in users whose Clerk **public metadata** contains `{"admin": true}` |

The patient view also offers an optional sign-in: a "Sign in" button at the bottom of the chat sidebar, replaced by the Clerk account button once signed in. Signing in switches to account history. Guest chats remain on the device and are never uploaded automatically. The button is hidden when the Clerk keys are missing or `RAG_AUTH_DISABLED` is set.

Set the keys from the Clerk dashboard (API keys page) in `.env` at the repository root. `python app.py` and Docker Compose both read it:

```bash
CLERK_PUBLISHABLE_KEY=pk_test_...
CLERK_SECRET_KEY=sk_test_...
```

To make a user an administrator, open the user in the Clerk dashboard and set their public metadata to `{"admin": true}`. Only the JSON value `true` counts. The server caches the admin check for 30 seconds.

The browser sends the Clerk session token as `Authorization: Bearer <token>`; the `__session` cookie is ignored so other sites cannot call the API with a visitor's cookie. To call a protected endpoint with `curl`, copy a token from the browser console of a signed-in page with `await Clerk.session.getToken()` (it expires after about a minute) and pass `-H "Authorization: Bearer $TOKEN"`.

`CLERK_AUTHORIZED_PARTIES` lists the origins of this app's pages, comma-separated (for example `https://stroke.example.org`); tokens issued for any other origin are rejected. It is required with a production (`pk_live_`) key and optional with a development (`pk_test_`) key. Optionally set `CLERK_JWT_KEY` (the PEM public key, to verify tokens without fetching Clerk's JWKS). Until sign-in is fully configured, the protected areas answer 503 and the server logs what is missing at startup. For local development or tests without Clerk, `RAG_AUTH_DISABLED=true` opens the developer workbench to everyone and disables account history; the server logs a warning when it starts this way. Docker Compose deliberately does not pass this setting through.

## Encrypted chat sync

Configure Clerk as above. In the repository root `.env`, enable the Compose profile
and set two independent secrets. Run `openssl rand -hex 32` twice and paste one
result into each placeholder. Keep these values across restarts.

```dotenv
COMPOSE_PROFILES=history
CHAT_DB_PASSWORD=<first result>
CHAT_ENCRYPTION_KEY=<second result>
```

Run `docker compose up -d chat-db` and then `python app.py`, or start the whole stack
with `docker compose up --build`. Postgres 16 uses the persistent `chat_data` volume
and listens locally on `127.0.0.1:55432` (override with `CHAT_DB_PORT`). The API
creates its table on first use. Sign in on two devices with the same account to
see synced conversations. The sidebar refreshes on focus, reconnect and every
30 seconds while visible. Wait for the sync confirmation before closing the tab.
During an outage, pending changes stay in memory and retry while the tab is open.

The server encrypts each conversation, including questions, answers, citations
and timestamps, with AES-256-GCM before writing it to Postgres. Account and chat
IDs, ciphertext lengths and deletion markers remain visible. The server can
decrypt chats. Keep the key separate from database backups and protect `.env`.
Losing or replacing the key makes existing history unreadable. Use HTTPS outside
localhost. To run the database integration test against the local service, use
`CHAT_TEST_POSTGRES=1 pytest tests/test_history.py`.

## Docker

The Docker setup is active at the repository root and targets the refactored app.

```bash
docker compose up --build
```

The container mounts `./pdfs` into `/app/pdfs`, stores the generated vector index in a named volume, and auto-ingests on first startup. The app is available at `http://127.0.0.1:8000`.

To deploy `main` automatically to staging and promote a tested image to production, see the [deployment guide](docs/DEPLOYMENT.md).

The image does not include the PDF corpus; mount one at `/app/pdfs` when running it outside Compose. `GET /ready` returns 200 once an index exists and 503 until then (or while the vector store is unreachable), and both Docker and Compose use it for health checks. `GET /health` returns 200 with diagnostic details to administrators (see [Sign-in](#sign-in)).

To run with Ollama generation using the Ollama app already running on your Mac:

```bash
open -a Ollama
curl http://localhost:11434/api/tags

RAG_GENERATION_BACKEND=ollama \
RAG_EMBEDDING_BACKEND=hash \
RAG_OLLAMA_BASE_URL=http://host.docker.internal:11434 \
docker compose up -d --build medical-rag
```

Inside Docker, `localhost` means the app container, not your Mac. Use
`http://host.docker.internal:11434` when the Ollama desktop app is running on the host.

To run Ollama as a Docker Compose service instead:

```bash
docker compose --profile ollama up -d ollama
docker exec -it stroke-medical-rag-ollama ollama pull llama3.1

RAG_GENERATION_BACKEND=ollama \
RAG_EMBEDDING_BACKEND=hash \
RAG_OLLAMA_BASE_URL=http://ollama:11434 \
docker compose --profile ollama up -d --build medical-rag
```

For semantic Ollama embeddings, also pull the embedding model and rebuild the index:

```bash
docker exec -it stroke-medical-rag-ollama ollama pull nomic-embed-text

RAG_GENERATION_BACKEND=ollama \
RAG_EMBEDDING_BACKEND=ollama \
RAG_OLLAMA_BASE_URL=http://ollama:11434 \
RAG_FORCE_REINGEST=true \
docker compose --profile ollama up -d --build medical-rag
```

The default Docker path still works without Ollama by using local hashing retrieval and extractive answers.

To run with a hosted OpenAI-compatible API for generation:

```bash
RAG_GENERATION_BACKEND=api \
RAG_API_KEY=sk-... \
RAG_API_GENERATION_MODEL=gpt-4o-mini \
docker compose up -d --build medical-rag
```

To use hosted API embeddings too, reingest because the vector index must match the embedding model:

```bash
RAG_GENERATION_BACKEND=api \
RAG_EMBEDDING_BACKEND=api \
RAG_API_KEY=sk-... \
RAG_API_GENERATION_MODEL=gpt-4o-mini \
RAG_API_EMBEDDING_MODEL=text-embedding-3-small \
RAG_FORCE_REINGEST=true \
docker compose up -d --build medical-rag
```

## Large Corpus Ingestion

The ingestion pipeline is designed to handle larger corpora without reprocessing every PDF on every run. It keeps a SQLite manifest, an extracted-text cache, and an embedding cache under `.rag/`.

```bash
python -m medical_rag.cli ingest --source pdfs
```

Useful flags:

```bash
python -m medical_rag.cli ingest --source pdfs --pdf-workers 4
python -m medical_rag.cli ingest --source pdfs --failed-only
python -m medical_rag.cli ingest --source pdfs --force
python -m medical_rag.cli ingest --source pdfs --no-resume
```

What this does:

- Skips the whole run quickly when the corpus and index are unchanged.
- Tracks file status in `.rag/manifest.sqlite`.
- Caches extracted text in `.rag/extracted/`.
- Reuses vectors already stored for unchanged chunks instead of re-embedding them.
- Deduplicates identical files by SHA-256.
- Records failed files so they can be retried with `--failed-only`.
- Detects scanned PDF pages and records them without running slow OCR by default.
- Reports per-stage timings in the ingestion response.

The API also supports background ingestion:

```bash
curl -X POST http://127.0.0.1:8000/ingest \
  -H "Content-Type: application/json" \
  -d '{"source_path":"pdfs","background":true,"pdf_workers":4}'

curl http://127.0.0.1:8000/ingest/status
```

Tuning knobs:

- `RAG_PDF_WORKERS`: parallel PDF extraction workers. Start with `2` to `4`.
- `RAG_EMBED_BATCH_SIZE`: how many chunks are embedded and written per batch. Start with `64`.
- `RAG_MANIFEST_PATH`: manifest SQLite path.
- `RAG_EXTRACTION_CACHE_DIR`: extracted text cache directory.

Keep embedding workers conservative with local Ollama. PDF parsing can be parallelized, but local model embedding usually benefits more from batching than from high concurrency.

For GPU-cluster ingestion into Qdrant, see `docs/SLURM_INGESTION.md` and the Slurm template at `scripts/slurm_ingest_qdrant.sbatch`.

## API

```bash
curl -X POST http://127.0.0.1:8000/ingest \
  -H "Content-Type: application/json" \
  -d '{"source_path":"pdfs"}'

curl -X POST http://127.0.0.1:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"question":"What does the indexed literature say about stroke rehabilitation?"}'
```

## Generation Backends

Default retrieval uses the built-in hashing vectorizer and default answers are extractive. Extractive mode cites retrieved passages, but it does not behave like a full chatbot. Use `api` or `ollama` generation for synthesized responses grounded in the retrieved PDF chunks.

### API generation

The `api` backend uses an OpenAI-compatible `/v1/chat/completions` endpoint. It is opt-in and does not remove Ollama support.

```bash
export RAG_GENERATION_BACKEND=api
export RAG_API_BASE_URL=https://api.openai.com/v1
export RAG_API_KEY=sk-...
export RAG_API_GENERATION_MODEL=gpt-4o-mini
export RAG_REQUEST_TIMEOUT_SECONDS=120
python app.py
```

For Gemini API compatibility, use Google's OpenAI-compatible base URL and a Gemini model:

```bash
export RAG_GENERATION_BACKEND=api
export RAG_API_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
export RAG_API_KEY=...
export RAG_API_GENERATION_MODEL=gemini-3.8-flash
export RAG_API_MAX_OUTPUT_TOKENS=800
export RAG_API_REASONING_EFFORT=low
export RAG_API_MAX_RETRIES=2
export RAG_REQUEST_TIMEOUT_SECONDS=120
python app.py
```

The same settings work for the CLI:

```bash
export RAG_GENERATION_BACKEND=api
export RAG_API_KEY=sk-...
python -m medical_rag.cli ask "What does SPAN-100 estimate?"
```

If you see `Generation backend was unavailable, so this answer uses extractive retrieval`, the API call failed and the system fell back to extractive retrieval. Check that `RAG_API_KEY` is set, `RAG_API_BASE_URL` points to an OpenAI-compatible base URL, the configured model is available, `RAG_REQUEST_TIMEOUT_SECONDS` is high enough for the provider response, and transient provider 429/5xx failures are being retried with `RAG_API_MAX_RETRIES`.

### Ollama generation

Install Ollama for macOS from the official download page:

https://docs.ollama.com/macos

After installing, start Ollama:

```bash
open -a Ollama
```

Verify that the local Ollama server is running:

```bash
curl http://localhost:11434/api/tags
ollama list
```

Pull the generation model:

```bash
ollama pull llama3.1
```

Then run the app with Ollama generation enabled:

```bash
export RAG_GENERATION_BACKEND=ollama
export RAG_OLLAMA_BASE_URL=http://localhost:11434
export RAG_OLLAMA_GENERATION_MODEL=llama3.1
python app.py
```

You can also use the CLI in Ollama mode:

```bash
export RAG_GENERATION_BACKEND=ollama
export RAG_OLLAMA_BASE_URL=http://localhost:11434
export RAG_OLLAMA_GENERATION_MODEL=llama3.1
python -m medical_rag.cli ask "What does SPAN-100 estimate?"
```

If you see `Generation backend was unavailable, so this answer uses extractive retrieval`, the app tried Ollama and fell back because generation failed. Check that `curl http://localhost:11434/api/tags` works, that `ollama list` includes `llama3.1:latest`, and that the app was restarted after setting the environment variables. The fallback message includes a `Backend error:` line with the exact failure.

To use Ollama embeddings, set `RAG_EMBEDDING_BACKEND=ollama` and re-run ingestion so the index matches the embedding model.
For the default `auto` embedding mode, Ollama embeddings are used only when the configured embedding
model is installed; otherwise the app falls back to hash embeddings.

## Answer Modes

The app supports two answer styles:

- `patient`: plain language, practical, and concise. This is the default.
- `clinician`: more technical and guideline-aware, with clinical caveats when the retrieved passages support them.

The browser UI has a Patient/Clinician dropdown for each question. The API accepts `answer_mode`:

```bash
curl -X POST http://127.0.0.1:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"question":"What is dysphagia after stroke?","answer_mode":"clinician"}'
```

The CLI supports the same setting:

```bash
python -m medical_rag.cli ask "What is dysphagia after stroke?" --mode clinician
```

Set a global default with:

```bash
export RAG_ANSWER_MODE=clinician
```

## Configuration

Environment variables:

- `RAG_CORPUS_DIR`: default `pdfs`
- `RAG_SOURCE_CATALOG_PATH`: optional curated bibliography JSON, default `source_catalog.json`
- `RAG_INDEX_PATH`: default `.rag/index.json`
- `RAG_CHUNK_SIZE_CHARS`: default `1400`
- `RAG_CHUNK_OVERLAP_CHARS`: default `220`
- `RAG_TOP_K`: default `5`
- `RAG_PDF_WORKERS`: default `1`
- `RAG_EMBED_BATCH_SIZE`: default `64`
- `RAG_MANIFEST_PATH`: default `.rag/manifest.sqlite`
- `RAG_EXTRACTION_CACHE_DIR`: default `.rag/extracted`
- `RAG_EMBEDDING_BACKEND`: `auto`, `hash`, `ollama`, `api`, `sentence-transformers`, or `remote`
- `RAG_GENERATION_BACKEND`: `extractive`, `ollama`, or `api`
- `RAG_SENTENCE_TRANSFORMERS_MODEL`: default `BAAI/bge-base-en-v1.5`
- `RAG_SENTENCE_TRANSFORMERS_DEVICE`: default `auto`; use `cuda` on GPU nodes
- `RAG_SENTENCE_TRANSFORMERS_BATCH_SIZE`: default `64`
- `RAG_EMBEDDING_SERVICE_URL`: default `http://localhost:8100`
- `RAG_EMBEDDING_SERVICE_TIMEOUT_SECONDS`: default `60`
- `RAG_EMBEDDING_SERVICE_TOKEN`: optional bearer token for `/embed`
- `RAG_EMBEDDING_SERVICE_EXPECTED_MODEL`: optional exact model name guard, for example `sentence-transformers:BAAI/bge-base-en-v1.5`
- `RAG_REMOTE_EMBED_BATCH_SIZE`: default `64`
- `RAG_EMBEDDING_SERVICE_MAX_BATCH_SIZE`: default `256`; server-side request limit
- `RAG_EMBEDDING_SERVICE_MAX_TEXT_CHARS`: default `20000`; server-side request limit
- `RAG_ANSWER_MODE`: `patient` or `clinician`
- `RAG_OLLAMA_BASE_URL`: default `http://localhost:11434`
- `RAG_OLLAMA_EMBEDDING_MODEL`: default `nomic-embed-text`
- `RAG_OLLAMA_GENERATION_MODEL`: default `llama3.1`
- `RAG_API_BASE_URL`: default `https://api.openai.com/v1`
- `RAG_API_KEY`: API key for hosted OpenAI-compatible generation or embeddings; `OPENAI_API_KEY` is also accepted
- `RAG_API_GENERATION_MODEL`: default `gpt-4o-mini`
- `RAG_API_EMBEDDING_MODEL`: default `text-embedding-3-small`
- `RAG_API_MAX_OUTPUT_TOKENS`: default `800`; set `0` to omit the cap
- `RAG_API_REASONING_EFFORT`: optional; for Gemini 3 models the app defaults to `low` when unset
- `RAG_API_MAX_RETRIES`: default `2` for retryable API `429`/`5xx` responses
- `RAG_REQUEST_TIMEOUT_SECONDS`: default `120`
- `RAG_LOG_LEVEL`: default `INFO`. Request failures, backend fallbacks, retries and skipped files
  are logged to stderr under the `medical_rag` logger; set `DEBUG` for more detail.
- `RAG_VECTOR_STORE`: `json` or `qdrant`. With docker compose, start the bundled server with
  `docker compose --profile qdrant up -d qdrant` or point `RAG_QDRANT_URL` at an external one.
- `RAG_QDRANT_URL`: default `http://localhost:6333`
- `RAG_QDRANT_DENSE_VECTOR_NAME`: default `dense`; the named vector the collection stores
- `RAG_QDRANT_API_KEY`: optional Qdrant API key
- `RAG_QDRANT_COLLECTION`: default `stroke_chunks`
- `RAG_QDRANT_BATCH_SIZE`: default `1024`. Points per upsert request (and per stale-point delete).
- `RAG_QDRANT_MAX_REQUEST_MB`: default `32`. Upserts are split to stay under this; keep it at or below
  the Qdrant server's `service.max_request_size_mb` (default 32). A 768-dim point is about 18 KB of JSON.
- `RAG_QDRANT_RECREATE_COLLECTION`: default `false`. Ingestion upserts into the existing collection and
  removes points whose source was deleted or re-chunked. Set `true` to drop and rebuild it, which is
  required when the embedding dimension or vector name changes.
- `RAG_QDRANT_TIMEOUT_SECONDS`: default `120`. Qdrant request timeout; collection creation on the shared host can take 5-10 seconds.
- `RAG_QDRANT_PREFER_GRPC`: default `false`. Use gRPC instead of REST; faster for bulk ingestion, and
  requires the Qdrant gRPC port to be reachable.
- `RAG_QDRANT_GRPC_PORT`: default `6334`. gRPC port on the `RAG_QDRANT_URL` host.
- `QDRANT_DATA_DIR` (docker compose only): absolute host directory for the `qdrant` service's storage.
  Defaults to the `qdrant_data` named volume under Docker's data root. Point it at a fast local disk;
  Qdrant fsyncs a 32 MB write-ahead log segment on every collection create, which takes seconds on slow volumes.
- `QDRANT_WAL_CAPACITY_MB` (docker compose only): Qdrant WAL segment size, upstream default `32`. On hosts
  with slow synchronous writes, `8` cuts collection creation from several seconds to about one.

Legacy Docker variables from the previous app are also accepted where they map cleanly:
`PDF_FOLDER`, `VECTOR_DB_PATH`, `CHUNK_SIZE`, `CHUNK_OVERLAP`, `TOP_K`, `OLLAMA_BASE_URL`,
`OLLAMA_MODEL`, and `OLLAMA_EMBEDDING_MODEL`.

## Frontend

The default page at `/` is a patient and caregiver question-and-answer view. It uses
plain-language patient mode and the server's configured retrieval defaults, with no
model settings, ingestion controls, or evaluation panels. Answers support readable
paragraphs/lists, inline citations, expandable sources per answer, copying, and retrying.
The collapsible sidebar shows separate conversations. Use **New chat**
to start a conversation while keeping earlier chats, search questions and answers, reopen a
chat, or delete it. Chats are grouped by their most recent activity. The sidebar becomes a
drawer on smaller screens. Existing single-thread browser history migrates automatically.
Signed-in chats sync to the account. Guest history uses unencrypted browser local storage and clearing site data removes it.
If storage is full or blocked, the app displays a notice and keeps changes for the current
page session only.
Each question is answered independently; previous messages are not sent to the model.

Open `/dev` for the developer workbench, including corpus ingestion, source search,
patient/clinician modes, `top_k`, system diagnostics, and the evaluation dashboard.
The workbench has four focused views:

- **Playground**: run a query, inspect its answer and scored evidence, copy the answer,
  or download the response and request settings as JSON. Results include separate
  index-load, retrieval, reranking, and generation timings.
- **Documents**: search the indexed library with 50-row pagination, run incremental
  ingestion, or expand advanced options for rebuilds, failed-file retries, workers, and OCR.
  Background indexing reconnects to its status when this view is opened.
- **Evaluations**: select questions, inspect expected evidence, run the suite, filter
  results by status, inspect missing terms and citations, and export evaluation JSON.
- **System**: inspect the active configuration and warnings, with API and Ollama details
  shown when relevant. A configured API key does not confirm provider connectivity.

This is a separate UI on the same server, not a separate deployment or an access-control
boundary. The existing API endpoints remain available.

The patient UI uses `static/index.html`, `static/patient.css`, and `static/patient.js`
and calls only `/status` and `/ask`. `/status` checks index availability without querying
Ollama. The developer UI uses `static/dev.html`, `static/dev.css`, and `static/dev.js`.
Both work without a frontend build step
or external assets; the included icons are from Lucide (license in `static/icons-LICENSE.txt`).

The previous UI has been preserved as `static/legacy-index.html` for reference, but it targets the old API surface and is not the active app.

### Query performance

Ingestion reuses unchanged vectors from the configured store. Query embeddings bypass
the legacy disk-cache wrapper, so asking a new question does not serialize a corpus-sized
cache. JSON search skips zero dimensions in sparse query vectors, selects only the top
candidates, and reuses document lengths and query-term IDF in BM25. Qdrant searches run
on the configured Qdrant service. Existing indexes do not require rebuilding for these
query optimizations.

`/ask` responses include `timings` for index loading, retrieval (including query embedding),
reranking, generation, and total pipeline time. A large JSON index still has a one-time
load cost after a server restart. Generation time also depends on the configured provider
and any retries; changing the model will not resolve slow retrieval.

### Answer Synthesis

API and Ollama generation combine relevant facts across passages even when no single passage
directly answers the whole question. The prompt defines three response behaviors: answer fully
supported questions directly; answer the supported portion of partial questions before naming
the specific gap; and explain insufficient evidence briefly without padding with unrelated text.
Sources' qualifications and conflicting findings must be preserved. The model must not invent
clinical recommendations to fill gaps or cite unrelated material as support.

This policy runs inside the existing generation call. It does not add an LLM judge, a second
retrieval request, or conversation memory. Extractive mode and API-error fallback still return
excerpts rather than synthesized answers. No-evidence responses are concise and do not instruct
patients to rebuild an index.

Clinician mode requests three sections: **Bottom Line**, **Supporting Evidence**, and
**Applicability and Limitations**. Recommendations, study findings, and synthesis should be
distinguished, with citations next to sourced claims. The UI renders these headings and lists
in the developer Playground's Clinician mode. Extractive clinician answers use the same sections
but explicitly state that no clinical synthesis was generated. Patient answers remain concise.

### Verifiable Sources

`/ask` now returns only passages actually referenced in the answer under `citations`. Other
retrieved passages are under `retrieved_evidence`. Original citation numbers are preserved:
an answer citing only `[3]` has citation ID 3, not a renumbered ID 1. API consumers that previously
used `citations` as the complete retrieval result must combine the two arrays and sort by `id`.

Both views separate cited sources from uncited results. Evidence includes the document title,
publisher and publication year when recorded, section, PDF page range, a short excerpt, and the
full indexed passage. Expand the passage to inspect its complete retrieved text. PDF links open
the original document at the first cited PDF page; these numbers may differ from printed page labels.
PDF-page highlighting is not implemented. The full indexed passage may contain parsing artifacts.

The original-file endpoint is `GET /evidence/{chunk_id}/document`. It resolves the chunk through
the JSON or Qdrant index, never accepts a filesystem path, and only serves PDFs inside
`RAG_CORPUS_DIR`. Symlinks outside that root are rejected. The API host must have the original
files at their indexed paths. Otherwise the UI marks the original PDF unavailable. For the
external library, run with `RAG_CORPUS_DIR=/Users/devshah/Downloads/pdfs` if that is where the
indexed originals still reside. No re-ingestion is needed for these presentation changes.

Publication dates and publishers are not guessed from filenames or PDF creation dates. To supply
verified metadata for an existing index, create `source_catalog.json` using the structure in
`source_catalog.example.json`. Keys must match indexed `source_id` values exactly. Supported fields
include `title`, `publisher`, and integer `publication_year`, plus the curation fields below. The optional catalog reloads on changes
without re-embedding. Unknown bibliography fields remain explicitly unrecorded in the UI.

`citation_validation` reports invalid IDs and answers that do not cite any retrieved passage.
These checks do **not** verify that the cited passage entails the clinical claim. Warnings are
visible in both views; an `ids_valid` result must not be interpreted as clinical validation.

### Library Curation

Open `/dev#documents` and use a document's metadata action to edit its classification and
applicability. The editor records:

- Document type: guideline, systematic review, trial, observational study, patient education,
  local protocol, other, or unclassified.
- Population and topic tags, jurisdiction, publication date (ISO `YYYY-MM-DD`), publication
  year when only the year is known, and document version.
- Status: unreviewed, current, superseded, or withdrawn; reviewer name and review notes.
- Replacement source for a superseded document, and curator-recorded disagreement notes.

Existing PDFs are **not** automatically classified or clinically reviewed. Missing information
stays unrecorded; uncurated metadata is labelled unreviewed. A curator's `current` status is not
an automated assessment of evidence quality or clinical correctness. Full dates and years must
agree. Superseded/withdrawn documents require a reason. Replacement links must refer to another
indexed source and cannot form cycles.

Changes are saved in `RAG_SOURCE_CATALOG_PATH` and take effect on the next query without index
rebuilding or embedding calls. `GET /library` returns document metadata, population/topic/
jurisdiction facets, and a catalog revision. `POST /library/documents` accepts `source_id`, a
complete `metadata` object, and that `revision`. A stale editor receives HTTP 409 rather than
overwriting another editor's changes. Writes use a cross-process lock and atomic file replacement.
The old three-field bibliography catalog remains supported. Large libraries can also maintain
the same validated JSON format directly; preserve exact indexed source IDs.

The Playground's **Library Scope** controls use `library_filters` on `/ask`, for example:

```json
{
  "question": "What does the literature say about caregiver education?",
  "answer_mode": "clinician",
  "library_filters": {
    "document_types": ["guideline", "local_protocol"],
    "populations": ["adults"],
    "topics": ["education"],
    "jurisdiction": "Canada",
    "reviewed_only": true,
    "include_inactive": false
  }
}
```

Values within a list are OR'ed; different fields are AND'ed. Tags are case-normalized, and
jurisdiction matches exactly ignoring case. Unrecorded metadata does not match a restriction.
An empty scope returns no evidence, not unrestricted results. These constraints apply before
candidate selection in JSON vector/BM25 and Qdrant searches. Use `library_filters` for curated
fields; the older `filters` parameter still refers to raw indexed metadata.

Superseded and withdrawn documents are excluded by default, including when requested by a raw
source-ID filter. `include_inactive=true` is only allowed with clinician mode, for historical
comparison; the evidence UI explicitly labels inactive sources and displays their status reason.
Unreviewed documents remain searchable unless `reviewed_only=true` is selected.

Disagreement records contain another indexed source, topic, each source's position, context
(such as different populations/settings), and optional PDF page references. Comparisons are
visible when either document is retrieved, including whether both texts were actually retrieved.
They are labelled curator-recorded and are not presented as independently verified findings.
The generator is instructed to cite differing retrieved positions separately, retain their
qualifications, and avoid inventing a resolution or claiming to have read a missing counterpart.
This is not automatic corpus-wide conflict detection; unrecorded conflicts still need review.

Metadata editing is an operator feature in the existing trusted developer workbench. The repository
does not add authentication for this endpoint; do not expose the workbench/edit API to untrusted users.

### Reviewing Answer Quality

To evaluate generation separately from retrieval, run the controlled cases from the same shell
that has your API or Ollama generation settings configured:

```bash
python3 -m medical_rag.answer_evaluation --mode patient --output .rag/answer-eval-patient.json
python3 -m medical_rag.answer_evaluation --mode clinician --output .rag/answer-eval-clinician.json
```

These use fixed, fictional pilot passages from `medical_rag/answer_eval_data.json`, so no corpus
ingestion or vector-store connection is needed. The cases cover combining sources, answering a
supported sub-question while acknowledging an unmeasured outcome, unrelated medication evidence,
and empty context. Each non-empty case uses one normal generation call, plus any configured
provider retries. Empty context does not call the provider.

Reports check expected concepts, citation IDs, limitation wording, backend failures, and selected
unsupported details. These are heuristic regression checks, not proof of coherence or clinical
correctness. Review every answer against its supplied passages and the included review criteria.
An evidence-gap statement can legitimately cite a passage; the checks cannot establish whether
the cited passage actually supports the claim. Prompt adherence also varies by model, so a
passing report is not a substitute for reviewing the answers.
Clinician-mode evaluation also checks section presence and ordering. JSON reports include
`claim_review`: a statement-by-statement worksheet paired with the exact passages referenced.
Each verdict starts as `not_reviewed`; a reviewer can mark it supported, partially supported,
unsupported, contradicted, or not a sourced claim. No model judge or automatic clinical approval
is implied. The corpus evaluation dashboard keeps retrieval metrics separate from cited-source
coverage, so an uncited but relevant passage still counts as retrieved evidence.
In-scope answers without cited evidence or with citation-ID warnings fail the corpus evaluation;
an uncited confident answer is not automatically counted as a refusal.

Run the shared evidence renderer's regression tests with `node --test tests/test_evidence_ui.cjs`.
The conversation sidebar also has optional browser regression tests. With the app running,
install Playwright in a temporary directory and run:

```bash
npm install --prefix /tmp/medical-rag-browser-check playwright
RUN_BROWSER_TESTS=1 NODE_PATH=/tmp/medical-rag-browser-check/node_modules \
  node --test tests/test_chat_history.cjs
```

On macOS the tests use installed Google Chrome. Elsewhere, install Playwright's Chromium
(`playwright install chromium`) or set `CHROME_PATH` to a browser executable.
Set `CHAT_TEST_URL` to test a server on a different port. Tests use isolated browser contexts
and stub answer requests, leaving existing user history and model providers untouched.

## Medical Safety

This project is for literature retrieval, research support, and education. It should not be used as a standalone diagnostic, treatment, or emergency decision system. Possible acute stroke symptoms require emergency medical services.

## Corpus Coverage

Answer quality is directly tied to what has been indexed. The system can only cite evidence that exists in the `pdfs/` folder.
`SOURCES.md` files are treated as acquisition notes and are intentionally excluded from ingestion.

### Adding new PDFs

1. Copy PDF files into `pdfs/`
2. Delete the stale index:
   ```bash
   rm -f .rag/index.json
   ```
3. Restart and re-ingest via the UI or `POST /ingest`

### Diet & nutrition coverage

The default corpus covers stroke systems of care, clinical trials, rehabilitation, and prevention guidelines. It contains limited diet and nutrition content. To improve answers for questions like *"What should I eat after a stroke?"*, download the sources listed in `pdfs/SOURCES.md` and re-ingest.

### Coverage gaps

If the system gives vague or unhelpful answers on a topic, the most likely cause is that no relevant source has been indexed. Add a credible PDF on that topic and re-ingest.

### Source quality preferences

Prefer:
- Clinical practice guidelines (AHA/ASA, Stroke Foundation, SIGN, ESPEN)
- Peer-reviewed systematic reviews and meta-analyses
- Public health / hospital patient education materials from named institutions

Avoid:
- Blog posts, news articles, or commercial health websites
- Sources without named authorship or institutional affiliation

## Evaluation

The eval suite provides a repeatable way to check retrieval quality, citation relevance, answer-term coverage, and refusal correctness. In-scope questions pass only when retrieval finds relevant evidence and the generated answer includes enough expected answer terms.

The developer UI at `/dev` includes an Evaluation dashboard. Click `Run Eval` to run the packaged eval suite against
the current index and model settings.

### Prerequisites

The server must be running and the index must be built before running evals:

```bash
source .venv/bin/activate
python app.py &
# Click Ingest in the UI, or:
curl -s -X POST http://localhost:8000/ingest -H "Content-Type: application/json" -d '{}'
```

The API exposes the same dashboard data:

```bash
curl http://localhost:8000/eval/questions
curl -s -X POST http://localhost:8000/eval/run \
  -H "Content-Type: application/json" \
  -d '{"answer_mode":"patient","top_k":5}'
```

### Run the CLI runner

```bash
# Default: hits http://localhost:8000
python tests/run_eval.py

# Custom server URL or data file
python tests/run_eval.py --url http://localhost:8000 --data medical_rag/eval_data.json
```

### Run via pytest

```bash
# Run live eval tests (requires running server)
RUN_LIVE_EVAL=1 pytest tests/test_eval_suite.py -m eval -v

# Run normal tests without live eval
pytest
```

### Metrics

| Metric | Description | Pass threshold |
|--------|-------------|----------------|
| Retrieval hit rate | Fraction of in-scope questions where retrieved citations contain expected source/topic hints | Track over time |
| Citation term coverage | Fraction of expected answer terms found in retrieved citation excerpts | Track over time |
| Answer term coverage | Fraction of expected answer terms found in the generated answer | At least `0.40` per in-scope question |
| Refusal accuracy | Out-of-scope questions where the system declines or returns no confident citation | Track over time |

### Adding new eval questions

Edit `medical_rag/eval_data.json`. Each entry needs:
- `id` — unique string
- `question` — the question text
- `expected_source_hints` — topic/source keywords expected in retrieved citation metadata or excerpts
- `expected_answer_terms` — keywords expected in the generated answer
- `should_refuse` — `true` for out-of-scope questions

## Switching Embedding Backends

The `RAG_EMBEDDING_BACKEND` setting controls how chunks are embedded:

| Value | Behaviour |
|-------|-----------|
| `auto` (default) | Uses Ollama semantic embeddings when the configured embedding model is installed; otherwise falls back to `hash` |
| `ollama` | Always use Ollama semantic embeddings (requires Ollama running) |
| `api` | Always use hosted OpenAI-compatible embeddings (requires `RAG_API_KEY`) |
| `sentence-transformers` | Use a local sentence-transformers model, usually with CUDA on an HPC/GPU node |
| `remote` | Use the standalone embedding service over HTTP |
| `hash` | Bag-of-words hashing — fast, no network, non-semantic |

Recommended Ollama embedding models:

- `nomic-embed-text`: good default local embedding model.
- `bge-m3`: stronger multilingual/general retrieval model when available in your Ollama install.

Recommended API embedding default:

- `text-embedding-3-small`: hosted OpenAI embedding model configured by default for `RAG_EMBEDDING_BACKEND=api`.

Pull the embedding model first:

```bash
ollama pull nomic-embed-text
```

**Important:** Changing the embedding backend invalidates the existing index. Re-run ingestion after
switching models:

```bash
source .venv/bin/activate
export RAG_EMBEDDING_BACKEND=ollama
python app.py
# Then click Ingest in the UI or POST /ingest
```

For API embeddings:

```bash
source .venv/bin/activate
export RAG_EMBEDDING_BACKEND=api
export RAG_API_KEY=sk-...
export RAG_API_EMBEDDING_MODEL=text-embedding-3-small
python app.py
# Then click Ingest in the UI or POST /ingest
```

For Docker:

```bash
RAG_EMBEDDING_BACKEND=ollama \
RAG_FORCE_REINGEST=true \
docker compose up -d --build medical-rag
```

### Remote embedding service

`remote` and `api` are both network backends but serve different purposes. `api` talks to a hosted
OpenAI-compatible provider using its own model catalogue. `remote` talks to this project's own
`embedder` service, which runs the same sentence-transformers model that Slurm ingestion used, so
query vectors are guaranteed to match the collection.

On the GPU host, start the embedding service:

```bash
docker compose --profile embedder up -d embedder
```

On the API host, point the app at that service:

```bash
export RAG_EMBEDDING_BACKEND=remote
export RAG_EMBEDDING_SERVICE_URL=http://<gpu-host>:8100
```

The remote service's model name must match the model used for ingestion. With Qdrant, points are filtered by the exact `embedding_model` payload, so a model-name mismatch returns no results.

The `RAG_HYBRID_ALPHA`, `RAG_MIN_RELEVANCE_SCORE`, and `RAG_RERANKER_BACKEND` settings control retrieval quality:

- `RAG_HYBRID_ALPHA=0.5` — blend weight for hybrid vector+BM25 search (RRF fusion)
- `RAG_MIN_RELEVANCE_SCORE=0.0` — filter out chunks below this score before generation
- `RAG_RERANKER_BACKEND=lexical` — post-retrieval reranker (`lexical` or `none`)
