from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return int(value)


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return float(value)


def _first_env(*names: str, default: str) -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value != "":
            return value
    return default


def _env_int_compat(default: int, *names: str) -> int:
    for name in names:
        value = os.getenv(name)
        if value is not None and value != "":
            return int(value)
    return default


def _env_float_compat(default: float, *names: str) -> float:
    for name in names:
        value = os.getenv(name)
        if value is not None and value != "":
            return float(value)
    return default


def _env_multiline(name: str) -> str | None:
    # PEM keys are often put in .env files on one line, with a literal backslash-n per newline.
    value = os.getenv(name, "").strip()
    return value.replace("\\n", "\n") or None


def _resolve_path(root: Path, value: str) -> Path:
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    return root / path


def _index_path_from_env(root: Path) -> Path:
    configured = os.getenv("RAG_INDEX_PATH")
    if configured:
        return _resolve_path(root, configured)

    legacy_vector_path = os.getenv("VECTOR_DB_PATH")
    if legacy_vector_path:
        path = _resolve_path(root, legacy_vector_path)
        if path.suffix:
            return path
        return path / "index.json"

    return _resolve_path(root, ".rag/index.json")


@dataclass(frozen=True)
class Settings:
    root_dir: Path
    corpus_dir: Path
    index_path: Path
    chunk_size_chars: int = 1400
    chunk_overlap_chars: int = 220
    top_k: int = 5
    embedding_backend: str = "auto"
    hash_embedding_dimensions: int = 768
    sentence_transformers_model: str = "BAAI/bge-base-en-v1.5"
    sentence_transformers_device: str = "auto"
    sentence_transformers_batch_size: int = 64
    embedding_service_url: str = "http://localhost:8100"
    embedding_service_timeout_seconds: float = 60.0
    embedding_service_token: str | None = None
    embedding_service_expected_model: str | None = None
    remote_embed_batch_size: int = 64
    embedding_service_max_batch_size: int = 256
    embedding_service_max_text_chars: int = 20000
    ollama_base_url: str = "http://localhost:11434"
    ollama_embedding_model: str = "nomic-embed-text"
    generation_backend: str = "extractive"
    ollama_generation_model: str = "llama3.1"
    api_base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    api_generation_model: str = "gpt-4o-mini"
    api_embedding_model: str = "text-embedding-3-small"
    api_max_output_tokens: int = 800
    api_reasoning_effort: str = ""
    api_max_retries: int = 2
    answer_mode: str = "patient"
    temperature: float = 0.1
    request_timeout_seconds: float = 120.0
    manifest_path: Path | None = None
    extraction_cache_dir: Path | None = None
    pdf_workers: int = 1
    embedding_batch_size: int = 64
    min_relevance_score: float = 0.0
    reranker_backend: str = "lexical"
    hybrid_alpha: float = 0.5
    vector_store_backend: str = "json"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None
    qdrant_collection: str = "stroke_chunks"
    qdrant_dense_vector_name: str = "dense"
    qdrant_batch_size: int = 1024
    qdrant_max_request_mb: float = 32.0
    qdrant_recreate_collection: bool = False
    qdrant_timeout_seconds: float = 120.0
    qdrant_prefer_grpc: bool = False
    qdrant_grpc_port: int = 6334
    chat_db_host: str = "127.0.0.1"
    chat_db_port: int = 55432
    chat_db_password: str = field(default="", repr=False)
    chat_encryption_key: str = field(default="", repr=False)
    clerk_publishable_key: str | None = None
    clerk_secret_key: str | None = None
    clerk_jwt_key: str | None = None
    clerk_authorized_parties: tuple[str, ...] = ()
    auth_disabled: bool = False
    source_catalog_path: Path | None = None

    @classmethod
    def from_env(cls, root_dir: Path | None = None) -> "Settings":
        root = (root_dir or Path.cwd()).resolve()
        corpus_dir = _resolve_path(root, _first_env("RAG_CORPUS_DIR", "PDF_FOLDER", default="pdfs"))
        index_path = _index_path_from_env(root)

        return cls(
            root_dir=root,
            corpus_dir=corpus_dir,
            index_path=index_path,
            chunk_size_chars=_env_int_compat(1400, "RAG_CHUNK_SIZE_CHARS", "CHUNK_SIZE"),
            chunk_overlap_chars=_env_int_compat(220, "RAG_CHUNK_OVERLAP_CHARS", "CHUNK_OVERLAP"),
            top_k=_env_int_compat(5, "RAG_TOP_K", "TOP_K"),
            embedding_backend=os.getenv("RAG_EMBEDDING_BACKEND", "auto").lower(),
            hash_embedding_dimensions=_env_int("RAG_HASH_EMBEDDING_DIMENSIONS", 768),
            sentence_transformers_model=os.getenv(
                "RAG_SENTENCE_TRANSFORMERS_MODEL", "BAAI/bge-base-en-v1.5"
            ),
            sentence_transformers_device=os.getenv("RAG_SENTENCE_TRANSFORMERS_DEVICE", "auto"),
            sentence_transformers_batch_size=_env_int("RAG_SENTENCE_TRANSFORMERS_BATCH_SIZE", 64),
            embedding_service_url=os.getenv(
                "RAG_EMBEDDING_SERVICE_URL", "http://localhost:8100"
            ),
            embedding_service_timeout_seconds=_env_float(
                "RAG_EMBEDDING_SERVICE_TIMEOUT_SECONDS", 60.0
            ),
            embedding_service_token=os.getenv("RAG_EMBEDDING_SERVICE_TOKEN") or None,
            embedding_service_expected_model=os.getenv(
                "RAG_EMBEDDING_SERVICE_EXPECTED_MODEL"
            ) or None,
            remote_embed_batch_size=_env_int("RAG_REMOTE_EMBED_BATCH_SIZE", 64),
            embedding_service_max_batch_size=_env_int(
                "RAG_EMBEDDING_SERVICE_MAX_BATCH_SIZE", 256
            ),
            embedding_service_max_text_chars=_env_int(
                "RAG_EMBEDDING_SERVICE_MAX_TEXT_CHARS", 20000
            ),
            ollama_base_url=_first_env(
                "RAG_OLLAMA_BASE_URL", "OLLAMA_BASE_URL", default="http://localhost:11434"
            ),
            ollama_embedding_model=_first_env(
                "RAG_OLLAMA_EMBEDDING_MODEL",
                "OLLAMA_EMBEDDING_MODEL",
                default="nomic-embed-text",
            ),
            generation_backend=os.getenv("RAG_GENERATION_BACKEND", "extractive").lower(),
            ollama_generation_model=_first_env(
                "RAG_OLLAMA_GENERATION_MODEL", "OLLAMA_MODEL", default="llama3.1"
            ),
            api_base_url=_first_env(
                "RAG_API_BASE_URL", "OPENAI_BASE_URL", default="https://api.openai.com/v1"
            ),
            api_key=_first_env("RAG_API_KEY", "OPENAI_API_KEY", default=""),
            api_generation_model=os.getenv("RAG_API_GENERATION_MODEL", "gpt-4o-mini"),
            api_embedding_model=os.getenv("RAG_API_EMBEDDING_MODEL", "text-embedding-3-small"),
            api_max_output_tokens=_env_int("RAG_API_MAX_OUTPUT_TOKENS", 800),
            api_reasoning_effort=os.getenv("RAG_API_REASONING_EFFORT", "").lower(),
            api_max_retries=_env_int("RAG_API_MAX_RETRIES", 2),
            answer_mode=os.getenv("RAG_ANSWER_MODE", "patient").lower(),
            temperature=_env_float_compat(0.1, "RAG_TEMPERATURE", "TEMPERATURE"),
            request_timeout_seconds=_env_float("RAG_REQUEST_TIMEOUT_SECONDS", 120.0),
            manifest_path=_resolve_path(
                root, os.getenv("RAG_MANIFEST_PATH", ".rag/manifest.sqlite")
            ) if os.getenv("RAG_MANIFEST_PATH", ".rag/manifest.sqlite") else None,
            extraction_cache_dir=_resolve_path(
                root, os.getenv("RAG_EXTRACTION_CACHE_DIR", ".rag/extracted")
            ) if os.getenv("RAG_EXTRACTION_CACHE_DIR", ".rag/extracted") else None,
            pdf_workers=_env_int("RAG_PDF_WORKERS", 1),
            embedding_batch_size=_env_int("RAG_EMBED_BATCH_SIZE", 64),
            min_relevance_score=_env_float("RAG_MIN_RELEVANCE_SCORE", 0.0),
            reranker_backend=os.getenv("RAG_RERANKER_BACKEND", "lexical").lower(),
            hybrid_alpha=_env_float("RAG_HYBRID_ALPHA", 0.5),
            vector_store_backend=os.getenv("RAG_VECTOR_STORE", "json").lower(),
            qdrant_url=os.getenv("RAG_QDRANT_URL", "http://localhost:6333"),
            qdrant_api_key=os.getenv("RAG_QDRANT_API_KEY") or None,
            qdrant_collection=os.getenv("RAG_QDRANT_COLLECTION", "stroke_chunks"),
            qdrant_dense_vector_name=os.getenv("RAG_QDRANT_DENSE_VECTOR_NAME", "dense"),
            qdrant_batch_size=_env_int("RAG_QDRANT_BATCH_SIZE", 1024),
            qdrant_max_request_mb=_env_float("RAG_QDRANT_MAX_REQUEST_MB", 32.0),
            qdrant_recreate_collection=os.getenv("RAG_QDRANT_RECREATE_COLLECTION", "false").lower()
            in {"1", "true", "yes", "on"},
            qdrant_timeout_seconds=_env_float("RAG_QDRANT_TIMEOUT_SECONDS", 120.0),
            qdrant_prefer_grpc=os.getenv("RAG_QDRANT_PREFER_GRPC", "false").lower()
            in {"1", "true", "yes", "on"},
            qdrant_grpc_port=_env_int("RAG_QDRANT_GRPC_PORT", 6334),
            chat_db_host=os.getenv("CHAT_DB_HOST", "127.0.0.1"),
            chat_db_port=_env_int("CHAT_DB_PORT", 55432),
            chat_db_password=os.getenv("CHAT_DB_PASSWORD", ""),
            chat_encryption_key=os.getenv("CHAT_ENCRYPTION_KEY", ""),
            clerk_publishable_key=os.getenv("CLERK_PUBLISHABLE_KEY", "").strip() or None,
            clerk_secret_key=os.getenv("CLERK_SECRET_KEY", "").strip() or None,
            clerk_jwt_key=_env_multiline("CLERK_JWT_KEY"),
            clerk_authorized_parties=tuple(
                party.strip().rstrip("/")
                for party in os.getenv("CLERK_AUTHORIZED_PARTIES", "").split(",")
                if party.strip()
            ),
            auth_disabled=os.getenv("RAG_AUTH_DISABLED", "false").lower()
            in {"1", "true", "yes", "on"},
            source_catalog_path=_resolve_path(root, os.getenv("RAG_SOURCE_CATALOG_PATH", "source_catalog.json")),
        )

    def with_paths(
        self, corpus_dir: Path | None = None, index_path: Path | None = None
    ) -> "Settings":
        return replace(
            self,
            corpus_dir=corpus_dir or self.corpus_dir,
            index_path=index_path or self.index_path,
        )

    def with_ingestion_options(
        self,
        pdf_workers: int | None = None,
        embedding_batch_size: int | None = None,
    ) -> "Settings":
        return replace(
            self,
            pdf_workers=pdf_workers or self.pdf_workers,
            embedding_batch_size=embedding_batch_size or self.embedding_batch_size,
        )
