"""Render an Answer as Markdown with numbered citations and verbatim source quotes."""
from __future__ import annotations

from .models import Answer


def to_markdown(ans: Answer, show_sources: bool = True) -> str:
    numbers: dict[str, int] = {}
    sources = []
    body = []
    for seg in ans.segments:
        refs = []
        for c in seg.citations:
            if c.passage_id not in numbers:
                numbers[c.passage_id] = len(numbers) + 1
                sources.append(c)
            refs.append(numbers[c.passage_id])
        marks = "".join(f"[{n}]" for n in sorted(set(refs)))
        body.append(seg.text + marks)
    out = ["".join(body).strip()]
    if ans.warnings:
        out.append("\n".join(f"> ⚠️ {w}" for w in ans.warnings))
    if show_sources and sources:
        lines = ["**Bronnen / Sources** (officiële tekst, letterlijk / official text, verbatim)"]
        for c in sources:
            quote = c.cited_text.replace("\n", "\n>   ")
            lines.append(f"\n[{numbers[c.passage_id]}] [{c.label}]({c.url})\n>   {quote}")
        out.append("\n".join(lines))
    out.append(f"*{ans.sources_note}*")
    out.append(f"*{ans.disclaimer}*")
    return "\n\n".join(p for p in out if p)
