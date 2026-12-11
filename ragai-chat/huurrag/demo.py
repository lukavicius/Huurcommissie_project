"""Demo stand-in for the LLM, so the interface can be tried without API access.

It makes no API calls. It does not write an answer: it lists the provisions the search
found, each with a real citation to the official text. The UI shows a banner in this mode.
"""
from __future__ import annotations

import re

from .llm import LLMReply
from .models import Passage

_EN = set("the a an is are my can i do does what how when who must landlord tenant rent "
          "lease my contract notice repair deposit".split())
_NL = set("de het een is zijn mijn kan ik wat hoe wanneer wie moet verhuurder huurder huur "
          "contract opzegging huurverhoging gebrek".split())


# Tiny English -> Dutch statutory-term glossary, a crude stand-in for the LLM rewrite step.
_GLOSSARY = [
    (r"notice|terminat|end (my|the|a) (lease|contract|tenancy)|evict|kick", "opzegging opzegtermijn huurovereenkomst"),
    (r"grounds", "gronden opzegging vordering"),
    (r"rent increase|raise the rent|increase (my|the) rent", "voorstel verhoging huurprijs"),
    (r"rent (decrease|reduction)|lower (my|the) rent|pay less", "vermindering verlaging huurprijs"),
    (r"repair|fix|leak|mou?ld|defect|broken|damp", "gebrek verhelpen herstel verhuurder"),
    (r"small repairs|tap|maintenance", "kleine herstellingen huurder"),
    (r"sublet|sub-let|lodger|airbnb", "onderhuur in gebruik geven"),
    (r"service charge|utilities", "servicekosten overzicht"),
    (r"sell|sale|buyer|new owner", "overdracht zaak huurovereenkomst"),
    (r"initial rent|starting rent", "aanvangshuurprijs redelijkheid huurcommissie"),
    (r"tribunal|huurcommissie", "huurcommissie verzoek uitspraak"),
    (r"spouse|partner|married", "echtgenoot geregistreerde partner medehuurder"),
    (r"died|death|passed away", "overlijden huurder voortzetting"),
    (r"renovat|insulation|improvement", "renovatie voorzieningen verhoging huurprijs"),
    (r"kitchen|alteration|change the", "veranderingen toevoegingen inrichting"),
    (r"move out|end of the lease|hand back", "einde huur ter beschikking stellen"),
    (r"business premises|shop|office", "bedrijfsruimte"),
]


class DemoLLM:
    demo = True

    def analyze(self, question: str, history: list[dict]) -> dict:
        q = question.lower()
        words = re.findall(r"[a-zà-ÿ]+", q)
        en = sum(w in _EN for w in words)
        nl = sum(w in _NL for w in words)
        queries = [nl_terms for pat, nl_terms in _GLOSSARY if re.search(pat, q)]
        return {"language": "en" if en > nl else "nl", "user_role": "unknown", "in_scope": True,
                "dutch_search_queries": [" ".join(queries)] if queries else [],
                "known_facts": [], "missing_facts": [],
                "contains_personal_data": False}

    def answer(self, system: str, question: str, history: list[dict],
               articles: list[list[Passage]]) -> LLMReply:
        en = "Write in English" in system
        lines = ["Demo mode, no AI answer. These provisions matched your question:\n" if en else
                 "Demomodus, geen AI-antwoord. Deze bepalingen passen bij je vraag:\n"]
        n = 1                                  # [Pn] numbering as in llm.format_passages
        for art in articles:
            if len(lines) <= 4:
                p = art[0]
                first = re.split(r"(?<=[.;:])\s+(?=[A-Z])", p.text.split("\n")[0])[0]   # one sentence
                snippet = first if len(first) < 180 else first[:177].rsplit(" ", 1)[0] + "…"
                lines.append(f"\n• {p.law_short} art. {p.article}: {snippet} [P{n}]")
            n += len(art)
        return LLMReply("".join(lines))
