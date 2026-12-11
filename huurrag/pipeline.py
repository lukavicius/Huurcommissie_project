"""End-to-end question answering: analyse -> retrieve -> answer with citations -> verify -> log."""
from __future__ import annotations

import time

from .config import SETTINGS, Settings
from .index import Retriever
from .llm import LLM, fit_context
from .models import Answer, AnswerSegment
from .privacy import log_interaction
from .prompts import (ANSWER_SYSTEM, DISCLAIMER, LANGUAGE_NAMES, MISSING_FACTS_ASK,
                      MISSING_FACTS_NONE, PROMPT_VERSION)
from .sources import check_freshness
from .verify import check, segments_from_text

_ROLE = {"tenant": "a tenant (huurder)", "landlord": "a landlord (verhuurder)",
         "unknown": "unknown (could be tenant or landlord; cover both perspectives if relevant)"}

_MSG = {
    "out_of_scope": {
        "nl": "Ik kan alleen vragen beantwoorden over huurrecht in Nederland.",
        "en": "I can only answer questions about Dutch tenancy law."},
    "no_sources": {
        "nl": ("Ik heb in de geladen wetteksten geen bepaling gevonden die deze vraag "
               "beantwoordt. Neem contact op met het Juridisch Loket of een huurteam."),
        "en": ("I could not find a provision in the loaded law texts that answers this "
               "question. Please contact the Juridisch Loket or a local huurteam.")},
    "blocked": {
        "nl": "De wetteksten zijn niet actueel genoeg om veilig te antwoorden.",
        "en": "The law texts are not current enough to answer safely."},
}


class RentalLawAssistant:
    def __init__(self, settings: Settings = SETTINGS, llm: LLM | None = None,
                 retriever: Retriever | None = None):
        self.s = settings
        self.llm = llm or LLM(settings)
        self.retriever = retriever or Retriever(settings=settings)

    def ask(self, question: str, history: list[dict] | None = None,
            role: str | None = None, session_id: str = "") -> Answer:
        t0 = time.time()
        history = history or []
        fresh = check_freshness(self.s)

        analysis = self.llm.analyze(question, history)
        lang = analysis["language"] if analysis["language"] in DISCLAIMER else "en"
        if role in ("tenant", "landlord"):
            analysis["user_role"] = role          # explicit UI choice beats inference

        def finish(segments, articles, warnings) -> Answer:
            retrieved = [p for a in articles for p in a]
            ans = Answer(
                segments=segments, disclaimer=DISCLAIMER[lang], sources_note=fresh.note,
                warnings=warnings, retrieved=[p.passage_id for p in retrieved],
                analysis=analysis, checks=check(segments, retrieved),
            )
            if ans.checks["citation_coverage"] < self.s.min_citation_coverage:
                ans.warnings.append(
                    "Some statements in this answer have no source citation; treat them with "
                    "extra caution." if lang != "nl" else
                    "Sommige uitspraken in dit antwoord hebben geen bronvermelding; wees extra voorzichtig.")
            if not ans.checks["verbatim_ok"]:          # fail closed
                ans.segments = [AnswerSegment(_MSG["no_sources"][lang])]
                ans.warnings.append("Citation verification failed (the answer cited a passage it was not given); answer withheld.")
            self._log(question, ans, session_id, time.time() - t0)
            return ans

        if not fresh.ok:
            return finish([AnswerSegment(_MSG["blocked"][lang])], [], fresh.warnings)
        if not analysis["in_scope"]:
            return finish([AnswerSegment(_MSG["out_of_scope"][lang])], [], [])

        queries = [question] + analysis["dutch_search_queries"]
        hits = self.retriever.search(queries)
        articles = fit_context(self.retriever.group_by_article(hits), self.s.max_context_chars)
        if not articles:
            return finish([AnswerSegment(_MSG["no_sources"][lang])], [], fresh.warnings)

        decisive = [m["fact"] for m in analysis["missing_facts"] if m["decisive"]]
        system = ANSWER_SYSTEM.format(
            language_name=LANGUAGE_NAMES.get(lang, "English"),
            role=_ROLE[analysis["user_role"]],
            missing_facts_instruction=(MISSING_FACTS_ASK.format(facts="; ".join(decisive))
                                       if decisive else MISSING_FACTS_NONE),
        )
        reply = self.llm.answer(system, question, history, articles)
        if not reply.text.strip() or reply.finish_reason == "content_filter":
            return finish([AnswerSegment(_MSG["no_sources"][lang])], articles, fresh.warnings)
        warnings = list(fresh.warnings)
        if reply.finish_reason == "length":
            warnings.append("The answer was cut off at the length limit." if lang != "nl" else
                            "Het antwoord is afgebroken bij de maximale lengte.")
        return finish(segments_from_text(reply.text, articles), articles, warnings)

    def _log(self, question: str, ans: Answer, session_id: str, seconds: float) -> None:
        a = ans.analysis
        log_interaction({
            "session": session_id,
            "prompt_version": PROMPT_VERSION,
            "model": getattr(self.llm, "answer_model", self.s.answer_model),
            "language": a.get("language"),
            "role": a.get("user_role"),
            "in_scope": a.get("in_scope"),
            "missing_facts": [m["fact"] for m in a.get("missing_facts", [])],
            "contains_personal_data": a.get("contains_personal_data"),
            "retrieved": ans.retrieved,
            "cited": ans.cited_passage_ids(),
            "checks": {k: v for k, v in ans.checks.items() if k != "uncited_segments"},
            "warnings": ans.warnings,
            "seconds": round(seconds, 2),
            "question": question,
            "answer": ans.text,
        }, self.s)
