# Huurrecht-assistent: RAG chat over Dutch tenancy law

A chat assistant for tenants and landlords that answers questions **only** from the official
Dutch law texts, cites the exact article and paragraph (lid) for every claim, shows the
verbatim official text, and states which law version it used.

Design decisions (law versioning, languages, missing facts, test thresholds, logging):
**[docs/DECISIONS.md](docs/DECISIONS.md)**.

## How it works

```
question ──► 1. analyse (TULIP, JSON)            language, role, Dutch statutory search terms,
                                                   known/missing facts, in scope?
         ──► 2. retrieve (local bge-m3 vectors)    glossary expansion, article scoring,
                                                   RRF-fused over all queries
         ──► 3. answer (TULIP + [P#] markers)      every lid sent as numbered passage [P1]..[Pn],
                                                   model tags each claim with its markers
         ──► 4. verify                             every marker is a passage we sent (fail closed),
                                                   citation coverage, stray quotes
         ──► 5. render + disclaimer + version note, log (PII-redacted)
```

```
huurrag/
  sources.py   fetch in-force versions from wetten.overheid.nl, verify hash, freshness policy
  parser.py    BWB XML -> one Passage per lid (verbatim text, official JCI link)
  index.py     Dutch BM25 (stemming, compound splitting), article grouping
  prompts.py   all prompt text + disclaimer (for legal review)
  llm.py       analysis + cited answer (TULIP, OpenAI-compatible API)
  verify.py    [P#] marker -> passage mapping and checks
  pipeline.py  orchestration, missing-fact and out-of-scope handling
  privacy.py   PII redaction, logging, retention
  render.py    Markdown with numbered sources
evaluation/    testset.jsonl, thresholds.json, run.py
tests/         offline unit tests (no network or API key needed)
main.py        CLI     app.py  web UI (Streamlit)
```

## Setup

```bash
pip install -r requirements.txt
# TULIP (TU Delft network or eduVPN). Values from docs.tulip.tudelft.nl:
export HUURRAG_LLM_BASE_URL=...   # OpenAI-compatible chat endpoint, ending in /v1
export HUURRAG_LLM_API_KEY=...
export HUURRAG_ANSWER_MODEL=...   # TULIP chat model alias
python main.py update     # download + index the laws (≈10 MB, ~1 min)
python main.py status
```

## Use

```bash
python main.py serve                           # web interface: http://127.0.0.1:8000
python main.py serve --demo                    # same, no API calls (shows matched provisions only)
streamlit run app.py                           # simpler alternative chat UI
python main.py chat --role tenant              # terminal chat
python main.py ask "Mag mijn verhuurder de huur zomaar verhogen?"
python main.py search "opzegging verhuurder"   # retrieval only, no API
```

## Test and evaluate

```bash
python -m pytest                     # offline unit tests
python main.py eval-retrieval        # lexical retrieval only, no API
python main.py eval-retrieval --rewrite   # with the LLM Dutch query rewrite (API)
python main.py eval-answers --limit 5     # end-to-end checks + faithfulness judge (API, costs money)
```

Results go to `evaluation/results/`. The command exits non-zero if a threshold fails.

## Configuration (env vars)

| Variable | Default | |
|---|---|---|
| `HUURRAG_LLM_BASE_URL`, `HUURRAG_LLM_API_KEY` | required | TULIP OpenAI-compatible endpoint and key |
| `HUURRAG_ANSWER_MODEL` / `HUURRAG_ANALYSIS_MODEL` | required / same as answer | TULIP model aliases |
| `HUURRAG_TEMPERATURE` | `0` | |
| `HUURRAG_JSON_MODE` | `json_schema` | `prompt` if the server does not support `response_format` (also automatic fallback) |
| `HUURRAG_LLM_MAX_RETRIES`, `HUURRAG_LLM_TIMEOUT` | `4`, `120` | retries on 503 / 429 (TULIP per-IP rate limit) |
| `HUURRAG_MAX_CONTEXT_CHARS` | `40000` | law text budget per prompt, fit to the model's context window |
| `HUURRAG_LOG_MODE` | `redacted` | `off`, `metadata`, `redacted` |
| `HUURRAG_LOG_RETENTION_DAYS` | `30` | |
| `HUURRAG_WARN_AFTER_DAYS` / `HUURRAG_BLOCK_AFTER_DAYS` | `7` / `30` | law freshness |
| `HUURRAG_TOP_K`, `HUURRAG_MAX_ARTICLES` | `12`, `6` | retrieval depth |

Add a law: add an entry to `config/sources.json` (BWB id from wetten.overheid.nl), then `python main.py update`.
