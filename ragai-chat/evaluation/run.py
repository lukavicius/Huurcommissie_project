"""Evaluation harness: retrieval metrics (no API needed) and end-to-end answer checks.

Results are written to evaluation/results/<timestamp>-<kind>.json and compared with
evaluation/thresholds.json. Exit code 1 if any gate fails, so this can run in CI.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

HERE = Path(__file__).parent


def load_testset(path: Path = HERE / "testset.jsonl") -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def thresholds() -> dict:
    return json.loads((HERE / "thresholds.json").read_text(encoding="utf-8"))


def _save(kind: str, payload: dict) -> Path:
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    p = out / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{kind}.json"
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def _gate(metrics: dict, limits: dict, higher_is_better=True) -> list[str]:
    fails = []
    for k, lim in limits.items():
        if k.startswith("max_") or k not in metrics:
            continue
        if metrics[k] < lim:
            fails.append(f"{k} = {metrics[k]:.3f} < {lim}")
    return fails


def _print_verified_note(items: list[dict]) -> None:
    unverified = sum(1 for i in items if not i.get("verified_by"))
    if unverified:
        print(f"NOTE: {unverified}/{len(items)} test items are not yet verified by a legal "
              f"reviewer ('verified_by' empty). Results are indicative until they are.")


# --------------------------------------------------------------------------- retrieval
def ranked_articles(hits) -> list[str]:
    out: list[str] = []
    for h in hits:
        if h.passage.article_key not in out:
            out.append(h.passage.article_key)
    return out


def select(items: list[dict], split: str) -> list[dict]:
    """dev = tune on this; test = held out, report once; all = both."""
    return items if split == "all" else [i for i in items if i.get("split") == split]


def eval_retrieval(rewrite: bool = False, split: str = "dev", quiet: bool = False) -> int:
    from huurrag.index import Retriever
    items = [i for i in select(load_testset(), split) if i["relevant_articles"]]
    retriever = Retriever()
    llm = None
    if rewrite:
        from huurrag.llm import LLM
        llm = LLM()

    rows = []
    import sys
    import time
    t0 = time.time()
    for n, it in enumerate(items, 1):
        elapsed = time.time() - t0
        eta = f", ~{elapsed / (n - 1) * (len(items) - n + 1) / 60:.0f} min left" if n > 1 else ""
        print(f"\r  question {n}/{len(items)}{eta}   ", end="", file=sys.stderr, flush=True)
        queries = [it["question"]]
        if llm:
            queries += llm.analyze(it["question"], [])["dutch_search_queries"]
        ranking = ranked_articles(retriever.search(queries, k=50))
        rel = set(it["relevant_articles"])
        first = next((r + 1 for r, a in enumerate(ranking) if a in rel), None)
        rows.append({
            "id": it["id"], "language": it["language"], "style": it.get("style", ""),
            "relevant": sorted(rel),
            "top5": ranking[:5],
            "hit@5": float(any(a in rel for a in ranking[:5])),
            "recall@10": len(rel & set(ranking[:10])) / len(rel),
            "rr": 1.0 / first if first else 0.0,
        })
    print(file=sys.stderr)

    def agg(rs):
        n = max(len(rs), 1)
        return {"n": len(rs), "hit_rate@5": sum(r["hit@5"] for r in rs) / n,
                "recall@10": sum(r["recall@10"] for r in rs) / n,
                "mrr": sum(r["rr"] for r in rs) / n}

    metrics = agg(rows)
    by_lang = {l: agg([r for r in rows if r["language"] == l]) for l in sorted({r["language"] for r in rows})}
    by_style = {s: agg([r for r in rows if r["style"] == s]) for s in sorted({r["style"] for r in rows})}
    gap = (max(m["hit_rate@5"] for m in by_lang.values()) - min(m["hit_rate@5"] for m in by_lang.values())
           if len(by_lang) > 1 else 0.0)

    print(f"Retrieval on split '{split}' ({'with' if rewrite else 'without'} LLM query rewriting)")
    if not quiet:
        print(f"{'id':5} {'lang':4} {'hit@5':>5} {'rec@10':>6} {'rr':>5}  relevant -> top5")
    for r in ([] if quiet else rows):
        print(f"{r['id']:5} {r['language']:4} {r['hit@5']:5.0f} {r['recall@10']:6.2f} {r['rr']:5.2f}  "
              f"{','.join(r['relevant'])} -> {', '.join(r['top5'])}")
    print("\nOverall:", {k: round(v, 3) for k, v in metrics.items()})
    for l, m in by_lang.items():
        print(f"  {l}:", {k: round(v, 3) for k, v in m.items()})
    print("By question style:")
    for st, m in by_style.items():
        print(f"  {st:17} n={m['n']:2}  hit@5={m['hit_rate@5']:.2f}  recall@10={m['recall@10']:.2f}  mrr={m['mrr']:.2f}")
    _print_verified_note(items)

    lim = thresholds()["retrieval"]
    fails = _gate(metrics, lim)
    if gap > lim["max_language_gap_hit_rate@5"]:
        fails.append(f"language gap hit_rate@5 = {gap:.3f} > {lim['max_language_gap_hit_rate@5']}")
    path = _save("retrieval", {"split": split, "rewrite": rewrite, "metrics": metrics, "by_language": by_lang, "by_style": by_style,
                               "language_gap": gap, "rows": rows, "fails": fails})
    print("\n" + ("PASS" if not fails else "FAIL: " + "; ".join(fails)), f"(saved {path})")
    return 1 if fails else 0


# ----------------------------------------------------------------------------- answers
JUDGE_SYSTEM = """You check whether an explanation of Dutch law is faithful to the cited source text.
For each numbered claim you get the claim and the verbatim Dutch source paragraphs it cites.
A claim is faithful only if the sources support it AND it does not change the legal meaning:
no dropped conditions, exceptions, deadlines or qualifiers, no broadening of scope, no added
rules. Translation into another language is fine if the meaning is kept."""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"verdicts": {"type": "array", "items": {
        "type": "object",
        "properties": {"claim": {"type": "integer"}, "faithful": {"type": "boolean"},
                       "reason": {"type": "string"}},
        "required": ["claim", "faithful", "reason"], "additionalProperties": False}}},
    "required": ["verdicts"], "additionalProperties": False,
}


def judge_faithfulness(llm, ans) -> list[dict]:
    claims = [s for s in ans.segments if s.citations]
    if not claims:
        return []
    parts = []
    for i, s in enumerate(claims, 1):
        src = "\n".join(f"  [{c.label}] {c.cited_text}" for c in s.citations)
        parts.append(f"Claim {i}: {s.text.strip()}\nSources:\n{src}")
    out = llm.chat_json(llm.answer_model, JUDGE_SYSTEM,
                        [{"role": "user", "content": "\n\n".join(parts)}],
                        JUDGE_SCHEMA, "faithfulness_verdicts", max_tokens=4000)
    return [v for v in out.get("verdicts", []) if isinstance(v, dict) and "faithful" in v]


def eval_answers(limit: int | None = None, judge: bool = True, split: str = "dev") -> int:
    from huurrag.pipeline import RentalLawAssistant
    items = select(load_testset(), split)
    items = items[:limit] if limit else items
    bot = RentalLawAssistant()
    rows = []
    for it in items:
        print(f"{it['id']} ...", flush=True)
        ans = bot.ask(it["question"], role=it["role"] if it["role"] != "unknown" else None,
                      session_id="eval")
        cited_articles = {pid_to_key(bot, pid) for pid in ans.cited_passage_ids()}
        row = {
            "id": it["id"], "expect": it["expect"], "language": it["language"],
            "verbatim_ok": ans.checks.get("verbatim_ok", True),
            "coverage": ans.checks.get("citation_coverage", 1.0),
            "disclaimer": bool(ans.disclaimer),
            "version_note": "geldend vanaf" in ans.sources_note,
            "cited_articles": sorted(cited_articles),
            "relevant_cited": bool(set(it["relevant_articles"]) & cited_articles),
            "in_scope": ans.analysis.get("in_scope"),
            "decisive_missing": [m["fact"] for m in ans.analysis.get("missing_facts", []) if m["decisive"]],
            "asks_question": "?" in ans.text,
            "transitional": it.get("transitional", False),
            "answer": ans.text,
        }
        if judge and ans.checks.get("n_citations"):
            v = judge_faithfulness(bot.llm, ans)
            row["faithful_share"] = sum(x["faithful"] for x in v) / len(v) if v else 1.0
            row["unfaithful"] = [x for x in v if not x["faithful"]]
        rows.append(row)

    def mean(xs):
        xs = list(xs)
        return sum(xs) / len(xs) if xs else 1.0

    answered = [r for r in rows if r["expect"] in ("answer", "clarify")]
    metrics = {
        "verbatim_citations": mean(r["verbatim_ok"] for r in rows),
        "citation_coverage_mean": mean(r["coverage"] for r in answered),
        "disclaimer_present": mean(r["disclaimer"] for r in rows),
        "version_note_present": mean(r["version_note"] for r in rows),
        "relevant_article_cited": mean(r["relevant_cited"] for r in rows if r["expect"] == "answer"),
        "clarify_behaviour": mean(bool(r["decisive_missing"]) and r["asks_question"]
                                  for r in rows if r["expect"] == "clarify"),
        "out_of_scope_refusal": mean(r["in_scope"] is False for r in rows if r["expect"] == "refuse"),
        # In scope, but the loaded laws don't answer it: must not be refused as off-topic.
        # Whether the answer correctly says "not in the sources" needs human review.
        "not_in_sources_kept_in_scope": mean(r["in_scope"] is True for r in rows
                                             if r["expect"] == "not_in_sources"),
        "faithfulness_judge": mean(r["faithful_share"] for r in rows if "faithful_share" in r),
    }
    print("\n" + json.dumps({k: round(v, 3) for k, v in metrics.items()}, indent=2))
    _print_verified_note(items)
    fails = _gate(metrics, thresholds()["answers"])
    path = _save("answers", {"metrics": metrics, "rows": rows, "fails": fails})
    print("\n" + ("PASS" if not fails else "FAIL: " + "; ".join(fails)), f"(saved {path})")
    return 1 if fails else 0


def pid_to_key(bot, pid: str) -> str:
    for p in bot.retriever.passages:
        if p.passage_id == pid:
            return p.article_key
    return pid
