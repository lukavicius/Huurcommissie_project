"""Offline tests (no network, no API key). Run: python -m pytest -q"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from huurrag.config import Settings
from huurrag.index import Retriever
from huurrag.models import Passage
from huurrag.parser import parse_bwb_xml
from huurrag.pipeline import RentalLawAssistant
from huurrag.privacy import redact
from huurrag.sources import Expression, check_freshness, select_expression
from huurrag.llm import LLM, LLMReply, fit_context, format_passages
from huurrag.verify import check, segments_from_text

FIXTURE = Path(__file__).parent / "fixture_bwb.xml"
LAW = {"bwb_id": "BWBR0005290", "title": "Burgerlijk Wetboek Boek 7", "short": "BW",
       "article_prefix": "7:", "articles": {"from": 201, "to": 310}}


@pytest.fixture
def passages() -> list[Passage]:
    return parse_bwb_xml(FIXTURE, LAW, "2026-10-08_0", "2026-10-08")


# --- parser -----------------------------------------------------------------------
def test_parser_splits_leden_and_keeps_text_verbatim(passages):
    ids = [p.passage_id for p in passages]
    assert ids == ["BWBR0005290:7:252:1", "BWBR0005290:7:252:2", "BWBR0005290:7:217:"]
    lid2 = passages[1]
    assert lid2.text.startswith("Het in lid 1 bedoelde voorstel dient te vermelden:")
    assert "\na. de geldende huurprijs;" in lid2.text            # list marker re-attached
    assert "jci1.3" in passages[0].url                            # persistent official link
    assert all("[vervallen" not in p.text.lower() for p in passages)


def test_parser_skips_out_of_range_and_repealed():
    ps = parse_bwb_xml(FIXTURE, LAW, "v", "2026-10-08")
    assert not any(p.article in ("7:100", "7:253") for p in ps)


# --- versioning -------------------------------------------------------------------
def test_select_expression_prefers_latest_publication():
    ex = [Expression("2026-01-01_0", "2026-01-01", "2026-06-30", "2026-01-01", "", "a"),
          Expression("2026-01-01_1", "2026-01-01", "2026-06-30", "2026-10-08", "", "b"),
          Expression("2026-07-01_0", "2026-07-01", "9999-12-31", "2026-07-01", "", "c")]
    assert select_expression(ex, dt.date(2026, 3, 1)).label == "2026-01-01_1"
    assert select_expression(ex, dt.date(2026, 12, 1)).label == "2026-07-01_0"


def test_freshness_warns_then_blocks(tmp_path):
    s = Settings(data_dir=tmp_path)
    (tmp_path / "manifest.json").write_text(json.dumps({
        "last_checked": "2026-11-01T00:00:00+00:00",
        "laws": {"X": {"title": "Wet X", "valid_from": "2026-01-01", "valid_to": "9999-12-31",
                       "upcoming_changes": []}}}))
    assert check_freshness(s, dt.date(2026, 11, 3)).ok and not check_freshness(s, dt.date(2026, 11, 3)).warnings
    f = check_freshness(s, dt.date(2026, 11, 20))
    assert f.ok and f.warnings
    assert not check_freshness(s, dt.date(2026, 12, 15)).ok
    assert "2026-01-01" in f.note


# --- retrieval --------------------------------------------------------------------
def test_retrieval_finds_relevant_article_and_explicit_ref(passages):
    r = Retriever(passages, Settings(min_bm25_score=0.0))
    assert r.search(["huurverhoging voorstel huurprijs"])[0].passage.article == "7:252"
    assert r.search(["wat zegt artikel 7:217"])[0].passage.article == "7:217"


# --- privacy ----------------------------------------------------------------------
def test_redaction():
    t = redact("Ik heet Jan de Vries, Kerkstraat 12a, 1012 AB, jan@x.nl, 06-12345678, "
               "NL91ABNA0417164300, BSN 123456782. Huur sinds 1 maart 2021.")
    for leak in ("Jan", "Kerkstraat", "1012 AB", "jan@x.nl", "06-12345678", "NL91", "123456782"):
        assert leak not in t
    assert "1 maart 2021" in t      # legally relevant facts that are not identifying stay


# --- citation mapping & checks ----------------------------------------------------
_ANSWER = ("Een voorstel tot huurverhoging moet onder meer de geldende huurprijs vermelden [P2]. "
           "Wilt u weten of uw contract voor of na 1 juli 2024 is ingegaan?")


def test_citations_map_to_exact_lid(passages):
    segs = segments_from_text(_ANSWER, [passages[:2]])
    c = segs[0].citations[0]
    assert c.passage_id == "BWBR0005290:7:252:2" and c.label == "BW art. 7:252 lid 2"
    assert c.verbatim_ok and c.cited_text == passages[1].text     # stored text, not model text
    assert "[P2]" not in "".join(s.text for s in segs)
    res = check(segs, passages[:2])
    assert res["citation_coverage"] == 1.0          # the question is not a substantive claim
    assert res["verbatim_ok"]


def test_marker_variants(passages):
    arts = [passages[:2], passages[2:]]
    for text in ("De huurprijs moet worden vermeld in het voorstel van de verhuurder [P1, P3].",
                 "De huurprijs moet worden vermeld in het voorstel van de verhuurder [P1][P3].",
                 "De huurprijs moet worden vermeld in het voorstel van de verhuurder [P1–P3]."):
        ids = {c.passage_id for c in segments_from_text(text, arts)[0].citations}
        assert {passages[0].passage_id, passages[2].passage_id} <= ids, text


def test_unknown_marker_fails_closed(passages):
    segs = segments_from_text("Een voorstel moet de geldende huurprijs vermelden volgens de wet [P9].",
                              [passages[:2]])
    assert not check(segs, passages)["verbatim_ok"]


def test_uncited_sentence_lowers_coverage(passages):
    segs = segments_from_text("De verhuurder mag de huur op elk moment verhogen zonder voorstel. "
                              "Een voorstel moet de geldende huurprijs vermelden in het document [P2].",
                              [passages[:2]])
    assert check(segs, passages)["citation_coverage"] == 0.5


def test_prompt_numbering_matches_mapping(passages):
    text = format_passages([passages[:2], passages[2:]])
    assert "[P3] (BW 7:217" in text and passages[2].text in text
    assert len(fit_context([passages[:2], passages[2:]], 10)) == 1      # keeps at least one


class _FakeClient:
    """Mimics openai.OpenAI().chat.completions.create."""
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return NS(choices=[NS(message=NS(content=r), finish_reason="stop")])


def test_analysis_json_with_fallback_to_prompt_mode():
    class Unsupported(Exception):
        status_code = 400
    good = json.dumps({"language": "EN", "user_role": "huurder", "in_scope": True,
                       "dutch_search_queries": ["opzegging"], "known_facts": [],
                       "missing_facts": [{"fact": "contract type", "decisive": True}],
                       "contains_personal_data": False})
    client = _FakeClient([Unsupported("response_format not supported"), "```json\n" + good + "\n```"])
    llm = LLM(Settings(answer_model="m"), client=client)
    a = llm.analyze("Can my landlord end my lease?", [])
    assert a["language"] == "en" and a["user_role"] == "unknown"           # normalised
    assert a["missing_facts"][0]["decisive"] is True
    assert "response_format" in client.calls[0] and "response_format" not in client.calls[1]
    assert "JSON schema" in client.calls[1]["messages"][0]["content"]


def test_stray_quote_detected(passages):
    from huurrag.models import AnswerSegment
    segs = [AnswerSegment('De wet zegt "de huurder mag altijd zonder opzegging vertrekken" en dat is zo.')]
    assert check(segs, passages)["stray_quotes"]


# --- pipeline with a fake LLM -------------------------------------------------------
class FakeLLM:
    def __init__(self, passages, analysis):
        self.p, self.a, self.sent = passages, analysis, None

    def analyze(self, q, h):
        return self.a

    def answer(self, system, q, h, articles):
        self.sent = (system, articles)
        flat = [p for a in articles for p in a]
        n = 1 + next(i for i, p in enumerate(flat) if p.passage_id == "BWBR0005290:7:252:2")
        return LLMReply(_ANSWER.replace("[P2]", f"[P{n}]"))


def _analysis(**kw):
    base = {"language": "nl", "user_role": "tenant", "in_scope": True,
            "dutch_search_queries": ["voorstel huurverhoging"], "known_facts": [],
            "missing_facts": [], "contains_personal_data": False}
    base.update(kw)
    return base


def _fresh_settings(tmp_path):
    s = Settings(data_dir=tmp_path, log_mode="redacted", min_bm25_score=0.0)
    (tmp_path / "manifest.json").write_text(json.dumps({
        "last_checked": dt.datetime.now(dt.timezone.utc).isoformat(),
        "laws": {"BWBR0005290": {"title": "BW7", "valid_from": "2026-10-08",
                                 "valid_to": "9999-12-31", "upcoming_changes": []}}}))
    return s


def test_pipeline_end_to_end_with_fake_llm(tmp_path, passages):
    s = _fresh_settings(tmp_path)
    llm = FakeLLM(passages, _analysis(missing_facts=[
        {"fact": "ingangsdatum contract", "why_it_matters": "overgangsrecht", "decisive": True}]))
    bot = RentalLawAssistant(s, llm=llm, retriever=Retriever(passages, s))
    ans = bot.ask("Ik heet Piet Jansen. Hoe moet de verhuurder een huurverhoging voorstellen?")
    assert ans.cited_passage_ids() == ["BWBR0005290:7:252:2"]
    assert "ingangsdatum contract" in llm.sent[0]          # missing-fact policy reached the prompt
    assert "geldend vanaf" in ans.sources_note and ans.disclaimer
    log = next((tmp_path / "logs").glob("*.jsonl")).read_text(encoding="utf-8")
    assert "Piet" not in log and "[NAME]" in log


def test_pipeline_out_of_scope_and_stale(tmp_path, passages):
    s = _fresh_settings(tmp_path)
    bot = RentalLawAssistant(s, llm=FakeLLM(passages, _analysis(in_scope=False, language="en")),
                             retriever=Retriever(passages, s))
    assert "Dutch tenancy law" in bot.ask("tax return?").text
    m = json.loads((tmp_path / "manifest.json").read_text())
    m["last_checked"] = "2020-01-01T00:00:00+00:00"
    (tmp_path / "manifest.json").write_text(json.dumps(m))
    bot.llm = FakeLLM(passages, _analysis())
    ans = bot.ask("huurverhoging?")
    assert not ans.cited_passage_ids() and ans.warnings
