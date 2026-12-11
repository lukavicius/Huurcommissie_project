"""Web interface: FastAPI backend + static single-page front end.

  python main.py serve            http://127.0.0.1:8000
  python main.py serve --demo     same, without API calls (shows matched provisions only)
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from huurrag.config import SETTINGS
from huurrag.index import Retriever
from huurrag.models import Answer
from huurrag.pipeline import RentalLawAssistant
from huurrag.privacy import new_session_id, purge_old_logs
from huurrag.prompts import DISCLAIMER
from huurrag.sources import check_freshness, load_manifest

STATIC = Path(__file__).parent / "static"


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=8000)


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    history: list[Turn] = Field(default_factory=list, max_length=20)
    role: str | None = Field(default=None, pattern="^(tenant|landlord)$")
    session_id: str | None = Field(default=None, max_length=32)


def create_app(demo: bool = False) -> FastAPI:
    app = FastAPI(title="Huurrecht-assistent", docs_url=None, redoc_url=None)
    retriever = Retriever()
    by_id = {p.passage_id: p for p in retriever.passages}
    if demo:
        from huurrag.demo import DemoLLM
        bot = RentalLawAssistant(llm=DemoLLM(), retriever=retriever)
    else:
        bot = RentalLawAssistant(retriever=retriever)
    purge_old_logs()

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/status")
    def status():
        f = check_freshness()
        m = load_manifest()
        return {
            "ok": f.ok, "warnings": f.warnings, "note": f.note, "demo": demo,
            "last_checked": m.get("last_checked", "")[:10],
            "laws": [{"title": l["title"], "version": l["version"], "valid_from": l["valid_from"]}
                     for l in m.get("laws", {}).values()],
            "disclaimer": DISCLAIMER,
            "session_id": new_session_id(),
            "log_mode": SETTINGS.log_mode,
            "log_retention_days": SETTINGS.log_retention_days,
        }

    @app.post("/api/ask")
    def ask(req: AskRequest):
        try:
            ans = bot.ask(req.question, [t.model_dump() for t in req.history],
                          role=req.role, session_id=req.session_id or "")
        except Exception as e:  # surface a readable error to the UI, details stay in the server log
            raise HTTPException(502, f"{type(e).__name__}: the assistant could not answer.") from e
        return serialize(ans, by_id, demo)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def serialize(ans: Answer, by_id: dict, demo: bool) -> dict:
    numbers: dict[str, int] = {}
    sources = []
    segments = []
    for seg in ans.segments:
        refs = []
        for c in seg.citations:
            if c.passage_id not in numbers:
                numbers[c.passage_id] = len(numbers) + 1
                p = by_id.get(c.passage_id)
                sources.append({
                    "n": numbers[c.passage_id], "label": c.label, "text": c.cited_text,
                    "url": c.url, "verbatim_ok": c.verbatim_ok,
                    "law_title": p.law_title if p else "", "article": p.article if p else "",
                    "paragraph": p.paragraph if p else "", "structure": p.structure if p else "",
                    "valid_from": p.valid_from if p else "", "version": p.version if p else "",
                })
            if numbers[c.passage_id] not in refs:
                refs.append(numbers[c.passage_id])
        segments.append({"text": seg.text, "refs": refs})
    a = ans.analysis or {}
    return {
        "segments": segments,
        "sources": sources,
        "warnings": ans.warnings,
        "disclaimer": ans.disclaimer,
        "sources_note": ans.sources_note,
        "language": a.get("language", "nl"),
        "missing_facts": [m for m in a.get("missing_facts", []) if m.get("decisive")],
        "plain_text": ans.text,
        "demo": demo,
    }
