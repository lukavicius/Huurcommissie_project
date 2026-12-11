"""Turn the model's answer into AnswerSegments and check the citation guarantees.

The model tags claims with markers like [P3] or [P2, P5] that refer to the numbered
passages it was sent (llm.format_passages). Each marker is mapped to its passage; the
text shown to the user is the stored official text of that passage, never text the
model wrote.

Checks (all deterministic, no LLM):
- verbatim / valid markers: every marker must point to a passage that was sent. An
  unknown marker means the model cited something it was not given: fail closed.
- coverage: share of substantive answer sentences that carry at least one citation.
- stray quotes: text the model put in quotation marks itself must occur verbatim in a
  retrieved passage; otherwise it is flagged.
"""
from __future__ import annotations

import re

from .models import AnswerSegment, Citation, Passage
from .parser import normalize_ws

_QUOTE = re.compile(r"[\"“„«]([^\"”«»]{20,})[\"”»]")
# [P1]  [P1, P3]  [P1-P3]  [P1–3]  [P1; P2]  [P1 en P2]
_MARK = re.compile(r"[ \t]*\[\s*(P\s*\d+(?:\s*(?:,|;|-|–|and|en|&)\s*P?\s*\d+)*)\s*\]")
# Sentence end: punctuation + space, followed by something that starts a sentence
# (not a digit, so "art. 7:248" is not split).
_SENT = re.compile(r"[.!?]+[\"”')]*\s+(?=[A-ZÀ-Ý\"“„'(\-•*])|\n\s*\n")


def _marker_numbers(inner: str) -> list[int]:
    nums = [int(x) for x in re.findall(r"\d+", inner)]
    if len(nums) == 2 and re.search(r"[-–]", inner):
        lo, hi = nums
        if 0 < hi - lo < 20:
            return list(range(lo, hi + 1))
    return nums


def _split_sentences(text: str) -> list[str]:
    parts, pos = [], 0
    for m in _SENT.finditer(text):
        parts.append(text[pos:m.end()])
        pos = m.end()
    parts.append(text[pos:])
    return [p for p in parts if p] or [text]


def segments_from_text(text: str, articles: list[list[Passage]]) -> list[AnswerSegment]:
    """Split the answer into sentences; the sentence a marker group follows gets its
    citations, and the markers are removed from the text."""
    passages = [p for art in articles for p in art]
    segs: list[AnswerSegment] = []
    pos = 0
    for m in _MARK.finditer(text):
        chunk = text[pos:m.start()]
        cites = []
        for n in _marker_numbers(m.group(1)):
            if 1 <= n <= len(passages):
                p = passages[n - 1]
                cites.append(Citation(p.passage_id, p.label, p.text, p.url, True))
            else:                                   # cited a passage it was not given
                cites.append(Citation(f"P{n}", f"P{n}", "", "", False))
        if not chunk.strip() and segs and segs[-1].citations:      # [P1][P2]
            segs[-1].citations.extend(c for c in cites if c not in segs[-1].citations)
        else:
            parts = _split_sentences(chunk)
            segs.extend(AnswerSegment(s) for s in parts[:-1])
            segs.append(AnswerSegment(parts[-1], cites))
        pos = m.end()
    if text[pos:]:
        segs.extend(AnswerSegment(s) for s in _split_sentences(text[pos:]))
    return segs


def _same(a: str, b: str) -> bool:
    return normalize_ws(a) == normalize_ws(b)


def is_substantive(text: str) -> bool:
    t = text.strip()
    if len(t) < 40:
        return False
    if t.endswith("?"):            # clarifying question to the user
        return False
    if t.endswith(":"):            # lead-in to a cited list ("These provisions apply:")
        return False
    return bool(re.search(r"[a-zA-Z]{3,}", t))


def check(segments: list[AnswerSegment], retrieved: list[Passage]) -> dict:
    subst = [s for s in segments if is_substantive(s.text)]
    cited = [s for s in subst if s.citations]
    all_cites = [c for s in segments for c in s.citations]
    corpus = normalize_ws(" ".join(p.text for p in retrieved)).lower()
    stray = [q for s in segments for q in _QUOTE.findall(s.text)
             if normalize_ws(q).lower() not in corpus]
    return {
        "n_segments": len(segments),
        "n_substantive": len(subst),
        "n_cited_substantive": len(cited),
        "citation_coverage": (len(cited) / len(subst)) if subst else 1.0,
        "n_citations": len(all_cites),
        "verbatim_ok": all(c.verbatim_ok for c in all_cites),
        "uncited_segments": [s.text.strip() for s in subst if not s.citations],
        "stray_quotes": stray,
    }
