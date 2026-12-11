"""Local multilingual embedding retrieval (no API calls, runs on CPU).

A multilingual model embeds English and Dutch into the same space, so an English
question finds the Dutch article without translation. Passage embeddings are cached
on disk per model and recomputed only when the indexed text changes.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

from .config import SETTINGS, Settings
from .models import Passage

# Query/passage prefixes some models were trained with.
_PREFIXES = {
    "intfloat/multilingual-e5": ("query: ", "passage: "),
}


def _device() -> str:
    """Use a GPU when one is available (much faster for the reranker), else CPU."""
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            return "mps"
    except ImportError:
        pass
    return "cpu"


def _prefixes(model_name: str) -> tuple[str, str]:
    for key, pre in _PREFIXES.items():
        if model_name.startswith(key):
            return pre
    return ("", "")


def passage_text(p: Passage) -> str:
    lid = f" lid {p.paragraph}" if p.paragraph else ""
    return f"{p.law_title}, artikel {p.article}{lid}. {p.structure}. {p.text}"


class DenseIndex:
    def __init__(self, passages: list[Passage], settings: Settings = SETTINGS):
        from sentence_transformers import SentenceTransformer   # heavy import, only when used
        self.name = settings.embed_model
        self.model = SentenceTransformer(self.name, device=_device())
        self.q_pre, self.p_pre = _prefixes(self.name)
        texts = [self.p_pre + passage_text(p) for p in passages]
        self.emb = self._load_or_build(texts, settings.index_file.parent)

    def _load_or_build(self, texts: list[str], folder: Path) -> np.ndarray:
        digest = hashlib.sha256(json.dumps([self.name, texts]).encode()).hexdigest()[:16]
        safe = self.name.replace("/", "__")
        path = folder / f"emb-{safe}-{digest}.npy"
        if path.exists():
            return np.load(path)
        emb = self.model.encode(texts, batch_size=32, normalize_embeddings=True,
                                show_progress_bar=len(texts) > 100)
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(f"emb-{safe}-*.npy"):      # drop stale caches of this model
            old.unlink()
        np.save(path, emb)
        return emb

    def scores(self, query: str) -> np.ndarray:
        return self.scores_many([query])[0]

    def scores_many(self, queries: list[str]) -> np.ndarray:
        """One batched encode for all queries (faster than one call each)."""
        q = self.model.encode([self.q_pre + x for x in queries], normalize_embeddings=True,
                              batch_size=16)
        return q @ self.emb.T


class Reranker:
    """Cross-encoder: reads question and passage together, slower but more precise."""

    def __init__(self, model_name: str):
        from sentence_transformers import CrossEncoder
        self.model = CrossEncoder(model_name, device=_device(), max_length=512)

    def scores(self, query: str, passages: list[Passage]) -> list[float]:
        return [float(x) for x in self.model.predict([(query, passage_text(p)) for p in passages],
                                                      batch_size=16)]
