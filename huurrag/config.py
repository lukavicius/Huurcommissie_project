"""Central configuration. Every value can be overridden with an environment variable."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path(_env("HUURRAG_DATA_DIR", str(ROOT / "data")))
    sources_file: Path = Path(_env("HUURRAG_SOURCES", str(ROOT / "config" / "sources.json")))

    # LLM: TU Delft TULIP, through its OpenAI-compatible API. Base URL, key and model
    # aliases come from the TULIP documentation (docs.tulip.tudelft.nl) and must be set;
    # TULIP is only reachable on the TU Delft network or via eduVPN.
    llm_base_url: str = _env("HUURRAG_LLM_BASE_URL", "")      # chat namespace, ending in /v1
    llm_api_key: str = _env("HUURRAG_LLM_API_KEY", "")
    answer_model: str = _env("HUURRAG_ANSWER_MODEL", "")
    analysis_model: str = _env("HUURRAG_ANALYSIS_MODEL", "")   # empty = same as answer_model
    temperature: float = float(_env("HUURRAG_TEMPERATURE", "0"))
    # Retries on 429 / 5xx (TULIP returns 503 when its per-IP rate limit is hit),
    # with exponential backoff by the OpenAI client.
    llm_max_retries: int = int(_env("HUURRAG_LLM_MAX_RETRIES", "4"))
    llm_timeout: float = float(_env("HUURRAG_LLM_TIMEOUT", "120"))
    # Structured output: "json_schema" (guided decoding) or "prompt" (schema in the
    # prompt, parsed and validated). json_schema falls back to prompt if refused.
    json_mode: str = _env("HUURRAG_JSON_MODE", "json_schema")
    # Upper bound on law text sent to the model, so the prompt fits the context window
    # of the TULIP model (~4 characters per token for Dutch).
    max_context_chars: int = int(_env("HUURRAG_MAX_CONTEXT_CHARS", "40000"))

    # Retrieval
    top_k_passages: int = int(_env("HUURRAG_TOP_K", "12"))
    max_articles_in_context: int = int(_env("HUURRAG_MAX_ARTICLES", "6"))
    min_bm25_score: float = float(_env("HUURRAG_MIN_SCORE", "1.0"))
    # Local multilingual embeddings (no API). Retrieval mode: hybrid | bm25 | dense
    retrieval_mode: str = _env("HUURRAG_RETRIEVAL", "dense")
    embed_model: str = _env("HUURRAG_EMBED_MODEL", "BAAI/bge-m3")
    dense_weight: float = float(_env("HUURRAG_DENSE_WEIGHT", "2.0"))   # BM25 has 2 views
    dense_candidates: int = int(_env("HUURRAG_DENSE_CANDIDATES", "30"))
    query_expansion: bool = _env("HUURRAG_QUERY_EXPANSION", "1") == "1"   # glossary.py
    expansion_weight: float = float(_env("HUURRAG_EXPANSION_WEIGHT", "0.5"))
    expansion_bm25_weight: float = float(_env("HUURRAG_EXPANSION_BM25_WEIGHT", "0.2"))  # keyword search on glossary phrases
    business_penalty: float = float(_env("HUURRAG_BUSINESS_PENALTY", "0.03"))  # off for business questions
    # Optional local cross-encoder that re-scores the top candidates ("" = off).
    rerank_model: str = _env("HUURRAG_RERANK_MODEL", "")
    rerank_candidates: int = int(_env("HUURRAG_RERANK_CANDIDATES", "30"))

    # Law freshness policy (see docs/DECISIONS.md, D1)
    warn_after_days: int = int(_env("HUURRAG_WARN_AFTER_DAYS", "7"))
    block_after_days: int = int(_env("HUURRAG_BLOCK_AFTER_DAYS", "30"))

    # Logging policy (see docs/DECISIONS.md, D5): off | metadata | redacted
    log_mode: str = _env("HUURRAG_LOG_MODE", "redacted")
    log_retention_days: int = int(_env("HUURRAG_LOG_RETENTION_DAYS", "30"))

    # Answer quality gate: share of substantive sentences that must carry a citation
    min_citation_coverage: float = float(_env("HUURRAG_MIN_COVERAGE", "0.95"))

    @property
    def sources_dir(self) -> Path:
        return self.data_dir / "sources"

    @property
    def manifest_file(self) -> Path:
        return self.data_dir / "manifest.json"

    @property
    def index_file(self) -> Path:
        return self.data_dir / "index" / "passages.jsonl"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    def laws(self) -> list[dict]:
        return json.loads(self.sources_file.read_text(encoding="utf-8"))["laws"]


SETTINGS = Settings()
