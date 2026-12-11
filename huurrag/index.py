"""Lexical retrieval over Dutch law passages (BM25 + Dutch stemming + explicit article refs).

Retrieval always runs in Dutch: non-Dutch questions are first rewritten into Dutch
legal search terms by the analysis step (see analyze.py / DECISIONS.md D2).
A dense (embedding) retriever can be added behind `Retriever.search` and fused with
reciprocal-rank fusion; the evaluation harness will show whether it pays off.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

import numpy as np
import snowballstemmer

from .config import SETTINGS, Settings
from .glossary import BUSINESS, expand_terms, is_business_premises
from .models import Passage

_STEM = snowballstemmer.stemmer("dutch")
_STOP = set("""
de het een en of in op aan van voor met door bij tot uit als dan dat die dit deze
is zijn wordt worden kan kunnen moet moeten mag mogen heeft hebben had zal zullen
niet geen ook nog wel om te ter ten over onder na naar tegen zo zoals waarbij waarin
hij zij ze hem haar hun wie wat welke waar wanneer hoe er indien tenzij alsmede
""".split())


def _words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", text)


class Decompounder:
    """Split Dutch compounds into parts that occur as words in the corpus
    ("huurverlaging" -> "huur" + "verlaging", "aanvangshuurprijs" -> "aanvangs|huurprijs"),
    so colloquial compounds match statutory phrasing. Parts are added, not substituted."""

    LINKS = ("", "s", "e", "en")

    def __init__(self, vocab: set[str]):
        self.vocab = {w for w in vocab if len(w) >= 4}

    def parts(self, w: str) -> list[str]:
        if len(w) < 8:
            return []
        for i in range(len(w) - 4, 3, -1):            # prefer the longest head
            head, tail = w[:i], w[i:]
            if tail not in self.vocab:
                continue
            for link in self.LINKS:
                if link and head.endswith(link) and head[: -len(link)] in self.vocab:
                    return [head[: -len(link)], tail]
                if not link and head in self.vocab:
                    return [head, tail]
        return []


_DECOMP: Decompounder | None = None


def tokenize(text: str) -> list[str]:
    out = []
    for w in _words(text):
        if w in _STOP or len(w) < 2:
            continue
        out.append(_STEM.stemWord(w))
        if _DECOMP:
            out.extend(_STEM.stemWord(p) for p in _DECOMP.parts(w))
    return out


def index_text(p: Passage) -> str:
    # Headings carry strong topical signal ("Het eindigen van de huur").
    return f"{p.structure} artikel {p.article} {p.text}"


def build_index(passages: list[Passage], settings: Settings = SETTINGS) -> None:
    settings.index_file.parent.mkdir(parents=True, exist_ok=True)
    with settings.index_file.open("w", encoding="utf-8") as f:
        for p in passages:
            f.write(json.dumps(p.to_dict(), ensure_ascii=False) + "\n")


def load_passages(settings: Settings = SETTINGS) -> list[Passage]:
    if not settings.index_file.exists():
        return []
    with settings.index_file.open(encoding="utf-8") as f:
        return [Passage.from_dict(json.loads(l)) for l in f if l.strip()]


@dataclass
class Hit:
    passage: Passage
    score: float


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(len(docs), 1)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for tf, ln in zip(self.tf, self.len):
            s = 0.0
            for t in query:
                if t in tf:
                    f = tf[t]
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * ln / self.avg))
            out.append(s)
        return out


_ART_REF = re.compile(r"(?:art(?:ikel)?\.?\s*)?(\d+)\s*:\s*(\d+[a-z]?)|art(?:ikel|icle)?\.?\s+(\d+[a-z]?)", re.I)


class Retriever:
    def __init__(self, passages: list[Passage] | None = None, settings: Settings = SETTINGS):
        global _DECOMP
        self.settings = settings
        self.passages = passages if passages is not None else load_passages(settings)
        _DECOMP = Decompounder({w for p in self.passages for w in _words(p.text)})
        self.bm25 = BM25([tokenize(index_text(p)) for p in self.passages])
        # Second view: whole articles. Lid-level text is short; the article as a whole
        # carries more context. Both rankings are fused.
        self.art_keys: list[tuple[str, str]] = []
        art_text: dict[tuple[str, str], list[str]] = {}
        for p in self.passages:
            k = (p.bwb_id, p.article)
            if k not in art_text:
                self.art_keys.append(k)
                art_text[k] = [p.structure, f"artikel {p.article}"]
            art_text[k].append(p.text)
        self.bm25_art = BM25([tokenize(" ".join(art_text[k])) for k in self.art_keys])
        self._art_first = {}
        for i, p in enumerate(self.passages):
            self._art_first.setdefault((p.bwb_id, p.article), i)
        self._business = np.array(
            [is_business_premises(p.article, p.law_short) for p in self.passages], dtype=float)
        self.mode = settings.retrieval_mode
        self.dense = None
        if self.mode in ("hybrid", "dense") and self.passages:
            from .dense import DenseIndex
            self.dense = DenseIndex(self.passages, settings)
        self.reranker = None
        if settings.rerank_model and self.passages:
            from .dense import Reranker
            self.reranker = Reranker(settings.rerank_model)

    def explicit_refs(self, text: str) -> set[str]:
        refs = set()
        for book, art, plain in _ART_REF.findall(text):
            if book:
                refs.add(f"{book}:{art}")
            elif plain:
                refs.add(plain)
        return refs

    def search(self, queries: list[str], k: int | None = None) -> list[Hit]:
        """Score each query separately and fuse with reciprocal-rank fusion, so the
        original question and the Dutch rewrites all contribute."""
        k = k or self.settings.top_k_passages
        fused: dict[int, float] = {}
        best: dict[int, float] = {}
        qualified: set[int] = set()        # hits strong enough to show at all
        if self.dense is not None and queries:
            w = self.settings.dense_weight if self.mode == "hybrid" else 1.0
            weighted = [(q, w) for q in queries]
            terms = expand_terms(queries[0]) if self.settings.query_expansion else []
            weighted += [(t, w * self.settings.expansion_weight) for t in terms]
            all_scores = self.dense.scores_many([q for q, _ in weighted])
            penalty = (0.0 if BUSINESS.search(" ".join(queries))
                       else self.settings.business_penalty) * self._business
            art_rrf: dict[tuple[str, str], float] = {}     # fused per article, across queries
            lid_best: dict[int, float] = {}                 # best similarity per passage
            for (q, qw), ds in zip(weighted, all_scores):
                ds = ds - penalty
                # Rank articles, not passages: best lid + 0.3 x second-best lid, so an
                # article with several matching leden beats one lucky sentence.
                art: dict[tuple[str, str], list[int]] = {}
                for i in ds.argsort()[::-1][:200]:
                    p = self.passages[int(i)]
                    art.setdefault((p.bwb_id, p.article), []).append(int(i))
                def art_score(ix, ds=ds):
                    return ds[ix[0]] + 0.3 * ds[ix[1] if len(ix) > 1 else ix[0]]
                ranked = sorted(art.items(), key=lambda kv: art_score(kv[1]), reverse=True)
                for rank, (key, ix) in enumerate(ranked[: self.settings.dense_candidates]):
                    art_rrf[key] = art_rrf.get(key, 0.0) + qw / (60 + rank)
                    for i in ix[:3]:
                        lid_best[i] = max(lid_best.get(i, -1.0), float(ds[i]))
            # Glossary phrases are statutory wording, so exact keyword search (BM25 over
            # whole articles) finds general provisions that never mention rent, such as
            # BW 6:265 for non-payment, which the embedding misses.
            lw = w * self.settings.expansion_bm25_weight
            for t in (terms if lw > 0 else []):
                asc = self.bm25_art.scores(tokenize(t))
                for rank, j in enumerate(sorted(range(len(asc)), key=lambda j: asc[j], reverse=True)[:3]):
                    if asc[j] <= 0:
                        break
                    key = self.art_keys[j]
                    art_rrf[key] = art_rrf.get(key, 0.0) + lw / (60 + rank)
            # Each article's leden in order of similarity; the best carries the article score.
            by_art: dict[tuple[str, str], list[int]] = {}
            for i in sorted(lid_best, key=lid_best.get, reverse=True):
                p = self.passages[i]
                by_art.setdefault((p.bwb_id, p.article), []).append(i)
            for key in art_rrf:
                if key not in by_art:               # found by keywords only
                    i = self._art_first[key]
                    by_art[key] = [i]
                    lid_best[i] = 0.0
            for key, ix in by_art.items():
                for j, i in enumerate(ix):
                    fused[i] = fused.get(i, 0.0) + art_rrf.get(key, 0.0) * (1.0 if j == 0 else 0.5)
                    best[i] = lid_best[i]
                    qualified.add(i)
        for q in (queries if self.mode != "dense" else []):
            toks = tokenize(q)
            if not toks:
                continue
            sc = self.bm25.scores(toks)
            ranked = sorted(range(len(sc)), key=lambda i: sc[i], reverse=True)[:50]
            for rank, i in enumerate(ranked):
                if sc[i] <= 0:
                    break
                fused[i] = fused.get(i, 0.0) + 1.0 / (60 + rank)
                best[i] = max(best.get(i, 0.0), sc[i])
                if sc[i] >= self.settings.min_bm25_score:
                    qualified.add(i)
            asc = self.bm25_art.scores(toks)
            aranked = sorted(range(len(asc)), key=lambda j: asc[j], reverse=True)[:30]
            for rank, j in enumerate(aranked):
                if asc[j] <= 0:
                    break
                i = self._art_first[self.art_keys[j]]      # represent article by its first lid
                fused[i] = fused.get(i, 0.0) + 1.0 / (60 + rank)
                best[i] = max(best.get(i, 0.0), asc[j])
                if asc[j] >= self.settings.min_bm25_score:
                    qualified.add(i)
        refs = set().union(*(self.explicit_refs(q) for q in queries)) if queries else set()
        for i, p in enumerate(self.passages):
            if p.article in refs:
                fused[i] = fused.get(i, 0.0) + 1.0      # explicit reference wins
                best[i] = max(best.get(i, 0.0), 99.0)
                qualified.add(i)
        order = [i for i in sorted(fused, key=fused.get, reverse=True) if i in qualified]
        if self.reranker is not None and order and queries:
            cand = order[: self.settings.rerank_candidates]
            rs = self.reranker.scores(queries[0], [self.passages[i] for i in cand])
            ranked = sorted(zip(cand, rs), key=lambda x: x[1], reverse=True)
            return [Hit(self.passages[i], s) for i, s in ranked][:k]
        return [Hit(self.passages[i], fused[i]) for i in order][:k]

    def article_passages(self, bwb_id: str, article: str) -> list[Passage]:
        return [p for p in self.passages if p.bwb_id == bwb_id and p.article == article]

    def group_by_article(self, hits: list[Hit], max_articles: int | None = None) -> list[list[Passage]]:
        """Expand hits to full articles (all leden) in rank order, so the model sees
        each lid in context; citations still point at the individual lid."""
        max_articles = max_articles or self.settings.max_articles_in_context
        seen: list[tuple[str, str]] = []
        for h in hits:
            key = (h.passage.bwb_id, h.passage.article)
            if key not in seen:
                seen.append(key)
            if len(seen) >= max_articles:
                break
        return [self.article_passages(b, a) for b, a in seen]
