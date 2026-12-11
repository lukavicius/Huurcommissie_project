"""Core data types shared across the pipeline."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Passage:
    """The smallest citable unit: one paragraph (lid) of one article of one law version.

    `text` is the verbatim official text (whitespace-normalised only). It is never
    rewritten, translated or summarised anywhere in the system.
    """

    passage_id: str          # e.g. "BWBR0005290:7:248:1"
    bwb_id: str              # e.g. "BWBR0005290"
    law_title: str           # e.g. "Burgerlijk Wetboek Boek 7"
    law_short: str           # e.g. "BW"
    article: str             # e.g. "7:248" for BW, "10" for Uhw
    paragraph: str           # lid number, "" if the article has no numbered leden
    text: str
    version: str             # expression label, e.g. "2026-10-08_0"
    valid_from: str          # datum_inwerkingtreding of the loaded version
    structure: str = ""      # e.g. "Titeldeel 4 > Afdeling 5 > ..."
    url: str = ""            # deep link to the article on wetten.overheid.nl

    @property
    def article_key(self) -> str:
        """Stable key used by the evaluation set, e.g. 'BW 7:248'."""
        return f"{self.law_short} {self.article}"

    @property
    def label(self) -> str:
        lid = f" lid {self.paragraph}" if self.paragraph else ""
        return f"{self.law_short} art. {self.article}{lid}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Passage":
        return cls(**d)


@dataclass
class Citation:
    passage_id: str
    label: str
    cited_text: str
    url: str
    verbatim_ok: bool       # cited_text matches the stored source passage exactly


@dataclass
class AnswerSegment:
    text: str
    citations: list[Citation] = field(default_factory=list)


@dataclass
class Answer:
    segments: list[AnswerSegment]
    disclaimer: str
    sources_note: str                   # which law versions were used + freshness
    warnings: list[str] = field(default_factory=list)
    retrieved: list[str] = field(default_factory=list)   # passage ids given to the model
    analysis: dict = field(default_factory=dict)
    checks: dict = field(default_factory=dict)            # verification metrics

    @property
    def text(self) -> str:
        return "".join(s.text for s in self.segments)

    def cited_passage_ids(self) -> list[str]:
        seen: list[str] = []
        for s in self.segments:
            for c in s.citations:
                if c.passage_id not in seen:
                    seen.append(c.passage_id)
        return seen
