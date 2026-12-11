"""Query expansion: everyday Dutch / English words -> statutory Dutch terminology.

People write "deposit", "borg" or "kick me out"; the law says "waarborgsom" and
"ontruiming". The embedding model bridges much of that gap, but not all of it. When a
pattern matches, the statutory terms are searched as an extra query and fused with
the original (lower weight). Local, instant, no API calls.

Entries describe general vocabulary of rental law. Add terms from real user questions,
never from the evaluation test set itself (that would inflate the scores).
"""
from __future__ import annotations

import re

GLOSSARY: list[tuple[str, str]] = [
    (r"deposit|borg\b|borgsom|waarborg", "waarborgsom terugbetalen"),
    (r"evict|kick (me|us|them) out|throw (me|us) out|uitzet|eruit (zetten|gooien)|ontruim",
     "ontruiming beëindiging huurovereenkomst"),
    (r"terminat|cancel|end (the|my) (lease|contract|tenancy)|opzeg", "opzegging huurovereenkomst opzegtermijn"),
    (r"rent increase|raise the rent|increase (the|my) rent|huurverhoging|huur (omhoog|verhogen)",
     "voorstel tot verhoging van de huurprijs"),
    (r"reduc\w* (the )?rent|rent reduction|huurverlaging|minder huur", "vermindering van de huurprijs huurverlaging"),
    (r"repair|maintenance|broken|fix|mou?ld|leak|damp|heating|onderhoud|kapot|schimmel|lekkage|vocht|verwarming",
     "gebrek herstel onderhoud verhuurder"),
    (r"small repairs|minor repairs|kleine reparatie|dripping|lekkende kraan", "kleine herstellingen voor rekening van de huurder"),
    (r"service (charge|cost)|servicekosten|stookkosten|energy bill|utilities", "servicekosten nutsvoorzieningen jaarlijks overzicht"),
    (r"tribunal|rent commission|huurcommissie", "huurcommissie uitspraak verzoek"),
    (r"sublet|sub-let|onderhuur|onderverhuur|airbnb", "onderhuur in gebruik geven aan een derde"),
    (r"temporary|fixed[- ]term|tijdelijk|bepaalde tijd", "huurovereenkomst voor bepaalde tijd"),
    (r"sell|sold|new owner|verkoop|verkocht|nieuwe eigenaar", "overdracht van het gehuurde koop breekt geen huur"),
    (r"renovat|verbouw|renovatie", "renovatie voorstel verhuurder"),
    (r"points|punten|woningwaardering|maximum rent|maximale huur", "puntenstelsel maximale huurprijs"),
    (r"too (high|much)|overpa|te hoog|te veel huur|aanvangshuur|initial rent|starting rent",
     "toetsing aanvangshuurprijs redelijkheid"),
    (r"withhold|stop paying|stop (the )?rent|huur (inhouden|stoppen|niet betalen)|opschort",
     "opschorting betaling huurprijs tekortkoming"),
    (r"arrears|not pa(id|ying)|(hasn.t|haven.t|isn.t|aren.t|doesn.t|don.t|stopped) pa(id|y|ying)|non-?payment|unpaid|"
     r"achterstand|betaal?t? (al )?\w* ?niet|niet (be)?ta?al|wanbetal",
     "betalingsachterstand tekortkoming in de nakoming ontbinding huurovereenkomst door de rechter"),
    (r"enter|inspect|viewing|keys?\b|binnenkom|bezichtig|sleutel", "toegang tot het gehuurde bezichtiging"),
    (r"partner|spouse|co-?tenant|medehuurder|samenwon", "medehuurder echtgenoot partner"),
    (r"died|death|passed away|overl|gestorven", "overlijden huurder voortzetting huur"),
    (r"discriminat|selection|selectie|good landlord|goed verhuurder", "goed verhuurderschap ongerechtvaardigd onderscheid"),
    (r"\broom\b|student|kamer", "onzelfstandige woonruimte"),
    (r"alteration|changes to the (house|apartment|home)|verander|aanpassing", "veranderingen en toevoegingen door de huurder"),
    (r"moving out|move out|end of (the )?(lease|tenancy)|oplever|verhuisd|vertrek",
     "einde huur oplevering staat van het gehuurde"),
]
_COMPILED = [(re.compile(p, re.I), t) for p, t in GLOSSARY]

# Questions about business premises; otherwise those articles get a small penalty,
# because most users ask about housing and the business articles look similar.
BUSINESS = re.compile(r"bedrijfsruimte|winkel|horeca|kantoor|business|shop|restaurant|caf[eé]|office|"
                      r"commercial|middenstand", re.I)


def expand_terms(question: str) -> list[str]:
    """Statutory search phrases for the question, one per matched topic. Searched as
    separate queries, so one topic ("ontruiming") does not drown out another
    ("betalingsachterstand")."""
    return list(dict.fromkeys(t for p, t in _COMPILED if p.search(question)))


def expand(question: str) -> str:
    return " ".join(expand_terms(question))


def is_business_premises(article: str, law_short: str) -> bool:
    if law_short != "BW" or not article.startswith("7:"):
        return False
    num = "".join(c for c in article[2:] if c.isdigit())
    return bool(num) and 290 <= int(num) <= 310
