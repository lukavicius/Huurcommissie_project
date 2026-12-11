"""LLM calls through the OpenAI-compatible API of TU Delft TULIP: query analysis and
the cited answer.

TULIP serves open models and has no native citation feature, so the retrieved leden
are sent as numbered passages [P1]..[Pn] and the model tags every claim with those
markers. `verify.segments_from_text` maps the markers back to passages; the official
text shown to the user always comes from our own store, never from the model.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .config import SETTINGS, Settings
from .models import Passage
from .prompts import ANALYSIS_SCHEMA, ANALYSIS_SYSTEM, JSON_INSTRUCTION


@dataclass
class LLMReply:
    text: str
    finish_reason: str = "stop"      # stop | length | content_filter | ...


class LLM:
    def __init__(self, settings: Settings = SETTINGS, client=None):
        self.s = settings
        self.answer_model = settings.answer_model
        self.analysis_model = settings.analysis_model or settings.answer_model
        self.json_mode = settings.json_mode
        if client is None:
            missing = [n for n, v in (("HUURRAG_LLM_BASE_URL", settings.llm_base_url),
                                      ("HUURRAG_LLM_API_KEY", settings.llm_api_key),
                                      ("HUURRAG_ANSWER_MODEL", settings.answer_model)) if not v]
            if missing:
                raise RuntimeError(
                    "TULIP is not configured; set " + ", ".join(missing) + " (see README, "
                    "values from docs.tulip.tudelft.nl). Use `serve --demo` to run without an LLM.")
            from openai import OpenAI
            client = OpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key,
                            max_retries=settings.llm_max_retries, timeout=settings.llm_timeout)
        self.client = client

    # ---- low-level ------------------------------------------------------------------
    def chat(self, model: str, system: str, messages: list[dict], max_tokens: int,
             response_format: dict | None = None) -> LLMReply:
        kwargs = dict(model=model, max_tokens=max_tokens, temperature=self.s.temperature,
                      messages=[{"role": "system", "content": system}] + messages)
        if response_format:
            kwargs["response_format"] = response_format
        resp = self.client.chat.completions.create(**kwargs)
        choice = resp.choices[0]
        return LLMReply(choice.message.content or "", choice.finish_reason or "stop")

    def chat_json(self, model: str, system: str, messages: list[dict], schema: dict,
                  name: str, max_tokens: int = 2000) -> dict:
        """JSON that matches `schema`. Uses guided decoding (response_format json_schema)
        when the server accepts it; otherwise puts the schema in the prompt. The result
        is parsed and checked for required keys either way, with one retry."""
        if self.json_mode == "json_schema":
            rf = {"type": "json_schema", "json_schema": {"name": name, "schema": schema, "strict": True}}
            try:
                reply = self.chat(model, system, messages, max_tokens, rf)
            except Exception as e:                      # server does not support it
                if getattr(e, "status_code", None) not in (400, 422):
                    raise
                self.json_mode = "prompt"
            else:
                try:
                    return _parse_json(reply.text, schema)
                except ValueError:
                    pass                                # retry below in prompt mode
        sys_json = system + "\n\n" + JSON_INSTRUCTION.format(schema=json.dumps(schema))
        err = None
        for _ in range(2):
            reply = self.chat(model, sys_json, messages, max_tokens)
            try:
                return _parse_json(reply.text, schema)
            except ValueError as e:
                err = e
        raise RuntimeError(f"LLM returned invalid JSON: {err}")

    # ---- step 1: analysis (language, Dutch search terms, facts) -----------------------
    def analyze(self, question: str, history: list[dict]) -> dict:
        msgs = _history(history) + [{"role": "user", "content": question}]
        a = self.chat_json(self.analysis_model, ANALYSIS_SYSTEM, msgs, ANALYSIS_SCHEMA,
                           "question_analysis")
        return normalise_analysis(a)

    # ---- step 2: answer with [P#] citation markers -------------------------------------
    def answer(self, system: str, question: str, history: list[dict],
               articles: list[list[Passage]]) -> LLMReply:
        content = (format_passages(articles) + "\n\nVraag / question:\n" + question)
        # Earlier turns are plain text without passages, so [P#] in this reply always
        # refers to the numbering of `articles`.
        msgs = _history(history) + [{"role": "user", "content": content}]
        return self.chat(self.answer_model, system, msgs, max_tokens=3000)


def number_passages(articles: list[list[Passage]]) -> list[Passage]:
    """Passage n (1-based) is [Pn] in the prompt."""
    return [p for art in articles for p in art]


def format_passages(articles: list[list[Passage]]) -> str:
    out, n = ["Bronnen (officiële wettekst, één passage per lid):"], 0
    for art in articles:
        p0 = art[0]
        out.append(f"\n=== {p0.law_title}, artikel {p0.article} — versie geldend vanaf "
                   f"{p0.valid_from} ({p0.structure}) ===")
        for p in art:
            n += 1
            lid = f"lid {p.paragraph}" if p.paragraph else "artikel"
            out.append(f"[P{n}] ({p.law_short} {p.article} {lid})\n{p.text}")
    return "\n".join(out)


def fit_context(articles: list[list[Passage]], max_chars: int) -> list[list[Passage]]:
    """Keep whole articles, in rank order, while the law text fits the budget (always
    at least the first)."""
    kept, total = [], 0
    for art in articles:
        size = sum(len(p.text) + 60 for p in art)
        if kept and total + size > max_chars:
            break
        kept.append(art)
        total += size
    return kept


def normalise_analysis(a: dict) -> dict:
    """Open models without guided decoding may bend the schema; coerce to safe values."""
    a["language"] = str(a.get("language") or "en").lower()[:2]
    if a.get("user_role") not in ("tenant", "landlord", "unknown"):
        a["user_role"] = "unknown"
    a["in_scope"] = a.get("in_scope") is not False          # unsure -> try to answer
    a["dutch_search_queries"] = [q for q in a.get("dutch_search_queries") or []
                                 if isinstance(q, str) and q.strip()][:4]
    a["missing_facts"] = [{"fact": str(m.get("fact", "")), "why_it_matters": str(m.get("why_it_matters", "")),
                           "decisive": bool(m.get("decisive"))}
                          for m in a.get("missing_facts") or [] if isinstance(m, dict) and m.get("fact")]
    a["known_facts"] = [m for m in a.get("known_facts") or [] if isinstance(m, dict)]
    a["contains_personal_data"] = bool(a.get("contains_personal_data"))
    return a


def _parse_json(text: str, schema: dict) -> dict:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in reply")
    try:
        data = json.loads(t[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(str(e)) from e
    missing = [k for k in schema.get("required", []) if k not in data]
    if missing:
        raise ValueError(f"missing keys {missing}")
    return data


def _history(history: list[dict]) -> list[dict]:
    return [{"role": h["role"], "content": h["content"]} for h in history[-6:]]
