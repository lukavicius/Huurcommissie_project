"""Command-line entry point.

  python main.py update                 fetch the in-force law versions and rebuild the index
  python main.py status                 show loaded versions, freshness and upcoming changes
  python main.py search "<query>"       retrieval only (no LLM), for debugging
  python main.py ask "<question>"       one question
  python main.py chat [--role tenant]   interactive chat in the terminal
  python main.py eval-retrieval         retrieval metrics vs. eval/testset.jsonl
  python main.py eval-answers           end-to-end answer checks (calls the API)
  python main.py purge-logs             delete logs older than the retention period
  python main.py serve [--demo]         web interface on http://127.0.0.1:8000
  streamlit run app.py                  simple alternative chat UI
"""
from __future__ import annotations

import argparse
import json
import sys

from huurrag.config import SETTINGS


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dutch rental law RAG assistant")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("update")
    sub.add_parser("status")
    p = sub.add_parser("search"); p.add_argument("query"); p.add_argument("-k", type=int, default=10)
    p = sub.add_parser("ask"); p.add_argument("question"); p.add_argument("--role", choices=["tenant", "landlord"])
    p = sub.add_parser("chat"); p.add_argument("--role", choices=["tenant", "landlord"])
    p = sub.add_parser("eval-retrieval"); p.add_argument("--rewrite", action="store_true",
                                                         help="use the LLM analysis step for query rewriting")
    p.add_argument("--split", choices=["dev", "test", "all"], default="dev",
                   help="dev: tune on this (default); test: held out, report once")
    p.add_argument("--quiet", action="store_true", help="only print the summary")
    p = sub.add_parser("eval-answers"); p.add_argument("--limit", type=int)
    p.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    sub.add_parser("purge-logs")
    p = sub.add_parser("serve"); p.add_argument("--demo", action="store_true",
                                                help="no API calls; show matched provisions only")
    p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)

    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")

    if args.cmd == "update":
        from huurrag.sources import update_all
        update_all()
    elif args.cmd == "status":
        from huurrag.sources import check_freshness, load_manifest
        m = load_manifest()
        print(json.dumps(m.get("laws", {}), indent=2) if m else "Nothing loaded.")
        f = check_freshness()
        print(("OK" if f.ok else "BLOCKED") + " - " + f.note)
        for w in f.warnings:
            print("WARNING:", w)
    elif args.cmd == "search":
        from huurrag.index import Retriever
        for h in Retriever().search([args.query], k=args.k):
            print(f"{h.score:6.2f}  {h.passage.label:18}  {h.passage.text[:110]}")
    elif args.cmd in ("ask", "chat"):
        from huurrag.pipeline import RentalLawAssistant
        from huurrag.privacy import new_session_id, purge_old_logs
        from huurrag.render import to_markdown
        purge_old_logs()
        bot, sid, history = RentalLawAssistant(), new_session_id(), []
        questions = [args.question] if args.cmd == "ask" else _prompt_loop()
        for q in questions:
            ans = bot.ask(q, history, role=args.role, session_id=sid)
            print("\n" + to_markdown(ans) + "\n")
            history += [{"role": "user", "content": q}, {"role": "assistant", "content": ans.text}]
    elif args.cmd == "eval-retrieval":
        from evaluation.run import eval_retrieval
        return eval_retrieval(rewrite=args.rewrite, split=args.split, quiet=args.quiet)
    elif args.cmd == "eval-answers":
        from evaluation.run import eval_answers
        return eval_answers(limit=args.limit, split=args.split)
    elif args.cmd == "serve":
        import uvicorn
        from web.server import create_app
        print(f"Open http://{args.host}:{args.port}" + ("  (demo mode, no API calls)" if args.demo else ""))
        uvicorn.run(create_app(demo=args.demo), host=args.host, port=args.port)
    elif args.cmd == "purge-logs":
        from huurrag.privacy import purge_old_logs
        print(f"Deleted {purge_old_logs()} log files older than {SETTINGS.log_retention_days} days.")
    return 0


def _prompt_loop():
    print("Huurrecht-assistent. Typ je vraag (leeg = stoppen). / Ask your question (empty = quit).")
    while True:
        try:
            q = input("> ").strip()
        except EOFError:
            return
        if not q:
            return
        yield q


if __name__ == "__main__":
    raise SystemExit(main())
