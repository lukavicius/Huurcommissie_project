# Design decisions

Status: draft for team review, 2026-12-06. Every decision names the code that enforces it,
so a change of decision is a change of code and shows up in review.

## Requirements -> how they are met

| Requirement | Mechanism | Where |
|---|---|---|
| Tenant **and** landlord | Role picked in UI (or inferred); prompt adapts; unknown role -> both perspectives | `pipeline._ROLE`, `app.py` |
| Answers from selected law documents only | Retrieval over the loaded laws only; prompt forbids outside legal knowledge; no hits -> "not found" instead of a guess | `index.py`, `prompts.ANSWER_SYSTEM` rule 1/6 |
| Every claim cited (law, article, lid) with a link to the exact passage | Every retrieved lid is sent as a numbered passage `[P1]..[Pn]`; the model must end each legal statement with its marker(s). Code maps each marker 1:1 to a lid; the link is the official JCI identifier of that lid on wetten.overheid.nl | `llm.format_passages`, `verify.segments_from_text` |
| Quotes verbatim | Quotes are never written by the model: the UI displays the stored official text of each cited passage. A marker that points to a passage that was not sent withholds the answer (**fail closed**). Model-written quotation marks are checked against the sources and flagged | `verify.check`, `pipeline.finish`, `prompts` rule 2 |
| Paraphrases keep legal meaning | Prompt rule 2 (keep conditions/exceptions/deadlines/scope); measured by an LLM judge per cited claim in the eval (threshold 0.95) | `prompts`, `evaluation/run.judge_faithfulness` |
| Retrieval evaluated against known articles | `evaluation/testset.jsonl` + `python main.py eval-retrieval` | `evaluation/` |
| Information, not advice + disclaimer | Disclaimer appended by code (not the model) to every answer, incl. refusals; prompt forbids personal advice | `prompts.DISCLAIMER`, `render.py` |

## D1. Law versions, updates and the risk of outdated law

**Decision.**
- **Source of truth:** the consolidated texts ("toestanden") in the official BWB repository behind wetten.overheid.nl. No third-party copies, no PDFs.
- **Loaded laws** (`config/sources.json`, 9 sources, 739 passages): BW Boek 7 Titel 4 *Huur* (art. 7:201-7:310); BW Boek 6 art. 6:262-6:265 (opschorting, ontbinding: withholding rent, termination for non-payment); Uitvoeringswet huurprijzen woonruimte; Besluit huurprijzen woonruimte; Wet goed verhuurderschap and Besluit goed verhuurderschap; Besluit kleine herstellingen and Besluit servicekosten, **including their annexes** (the lists of small repairs and of service costs, one passage per lettered item or numbered section); Overgangswet nieuw BW art. 205-208j (transitional rental law, e.g. art. 208ha lid 2: fixed-term contracts concluded before the Wet vaste huurcontracten keep the old art. 7:271). The Wet vaste huurcontracten and Wet betaalbare huur themselves were not kept: they are amending acts whose remaining own text is only evaluation and citation clauses; their content is in BW 7, the Uhw and the Overgangswet.
- **Version selection:** the version **in force on the reference date** (today). If a version was republished with corrections (`_1`, `_2`), the latest publication wins.
- **Integrity:** every downloaded file is checked against the SHA-512 hash in the official manifest. Same size but different hash -> nothing is loaded. If hash **and** size differ, the official manifest itself is out of date (seen for the Besluit kleine herstellingen and Besluit servicekosten, whose manifests list an old file size); the file is then loaded, marked `unverified` in `data/manifest.json` and a warning is logged (`sources.check_integrity`).
- **Traceability:** `data/manifest.json` records per law: version label, in-force date, hash, source URL, retrieval time. Every passage carries its version; every answer prints which versions were used and when they were last checked.
- **Update process:** `python main.py update` re-reads the manifests, downloads changed versions, re-indexes, and reports `[CHANGED]`. Schedule it **daily** (Windows Task Scheduler / cron). After a change: re-run `eval-retrieval` (and `eval-answers` before release).
- **Staleness policy:** last check > 7 days -> warning on every answer; > 30 days, or a loaded version past its end date -> **answers are disabled** until an update runs.
- **Announced changes:** if the manifest lists a future version, answers mention the date a change takes effect.
- **Old law:** we load only the current version. When the user's situation may fall under an older version or transitional law (*overgangsrecht*), e.g. a contract from before a change, the answer must say so (prompt rule 7). Loading historical versions per contract date is out of scope for v1.

**Known gaps:** the annexes of the Besluit huurprijzen woonruimte (the *woningwaarderingsstelsel* points tables) are in `<bijlage>` elements and are not indexed yet. Ministerial regulations (annual maximum increase percentages, *liberalisatiegrens*) are not loaded, so the system cannot give current amounts and must say so. Case law and Huurcommissie policy (*beleidsboeken*) are out of scope.

## D2. Document language vs. user language

**Decision.**
- **Documents:** Dutch only, the official text. No (unofficial) English translations are indexed, because they are not legally authoritative and can drift in meaning.
- **Users:** Dutch and English are supported and tested. Other languages: answered in English (the disclaimer falls back to English).
- **Retrieval:** the document side is always Dutch. A local multilingual embedding model (`BAAI/bge-m3`) maps English and Dutch questions into the same space as the Dutch law text, so no translation is needed. The LLM analysis step additionally produces Dutch queries in **statutory** terminology ("can my landlord kick me out" -> "opzegging huurovereenkomst door verhuurder"); all queries are searched and the rankings fused (RRF).
- **Answers:** in the user's language. Dutch legal terms are kept in Dutch with an explanation ("huurcommissie (rent tribunal)").
- **Citations:** always the verbatim **Dutch** text with a link. An English explanation is a paraphrase *citing* the Dutch passage; it is never presented as a quotation or an official translation.
- **Measured:** the retrieval eval reports metrics per language; the gap in hit-rate@5 between Dutch and English must be <= 0.10.

## D3. Missing facts and conflicting sources

**Missing facts.** The analysis step lists facts the answer depends on (contract start date, fixed/indefinite term, *zelfstandige/onzelfstandige woonruimte*, regulated/free sector, housing vs. business premises, ...) and marks each as *decisive* or not.
- **Decisive fact missing:** the answer first names the missing facts and asks for them, and then, only where the sources support it, gives the rule per possibility ("If your contract is for an indefinite period, ...; if it is for a fixed period of 2 years or less, ..."), each with citations. It never silently assumes one.
- **Non-decisive:** answer normally; mention the assumption.
- The chat keeps the last turns, so a user's follow-up ("it started in 2019") is used in the next answer.

**Conflicting sources.** The model must show both provisions with citations and resolve only when the text itself does so ("in afwijking van artikel 228", "tenzij", "van ... kan niet ten nadele van de huurder worden afgeweken"). It never resolves a conflict from outside knowledge and refers to an expert. A contract clause that contradicts the law is treated the same way: the answer cites the statutory rule and any non-derogation provision (e.g. art. 7:271 lid 8) instead of judging the contract.

## D4. Test set and acceptance thresholds ("good enough" as a number)

**Test set** (`evaluation/testset.jsonl`): each item has a question, language, role, the relevant articles, and the expected behaviour (`answer`, `clarify`, `refuse`). The set has 76 items: 34 seed items plus 42 team questions in 9 styles (informal, keyword, formal, long, procedure, multi-part, vague, leading, out of scope); 50/50 Dutch/English. Expected behaviour: `answer` 59, `clarify` 7, `refuse` 4, `not_in_sources` 4 (in scope, but the loaded laws don't answer it), `correct_premise` 2 (leading question with a premise the law doesn't support). `transitional: true` marks questions where an older version of the law may apply. Article references were checked against the loaded text, **but each item must be signed off by a legal reviewer** (`verified_by`). Target before acceptance: **>= 100 verified items**, written from real questions (e.g. Huurcommissie/Juridisch Loket FAQs), not from the law text, so that retrieval isn't tested on its own wording.

**Thresholds** (`evaluation/thresholds.json`, all must pass):

| Metric | Threshold | Why |
|---|---|---|
| Retrieval hit-rate@5 (at least one relevant article in top 5) | >= 0.90 | the model sees ~6 articles |
| Retrieval recall@10 | >= 0.85 | multi-article questions |
| Retrieval MRR | >= 0.70 | |
| Language gap (hit-rate@5, nl vs en) | <= 0.10 | D2 |
| Verbatim citations | **1.00** | hard requirement |
| Citation coverage (substantive sentences with a citation, mean) | >= 0.95 | "every claim cited" |
| Disclaimer present / version note present | **1.00** | |
| Relevant article cited (answerable items) | >= 0.85 | |
| Clarification on `clarify` items | >= 0.90 | D3 |
| Out-of-scope refusal | **1.00** | |
| Faithfulness (LLM judge, per cited claim) | >= 0.95 | paraphrase keeps meaning; judge to be spot-checked by a human on 20 % of items |

**Retrieval results (2026-12-06, seed set of 32 answerable items, no LLM involved):**

| Retriever | hit@5 | recall@10 | MRR | hit@5 en / nl |
|---|---|---|---|---|
| BM25 (Dutch stemming + compound splitting) | 0.34 | 0.38 | 0.26 | 0.06 / 0.63 |
| multilingual-e5-small, dense | 0.69 | 0.73 | 0.60 | 0.50 / 0.88 |
| multilingual-e5-base, dense | 0.81 | 0.75 | 0.60 | 0.75 / 0.88 |
| multilingual-e5-base, hybrid with BM25 | 0.69 | 0.77 | 0.53 | 0.75 / 0.63 |
| **BAAI/bge-m3, dense (default)** | **0.91** | **0.94** | **0.83** | 0.88 / 0.94 |

**On the extended set (76 items, 68 with known articles, incl. 42 team questions; 2026-12-06), bge-m3 dense:** hit@5 0.79, recall@10 0.70, MRR 0.63, i.e. **below the thresholds**. On the 36 team questions alone hit@5 is ~0.69 vs 0.91 on the seed questions: the seed set was written close to the statutory wording and overstated quality. Weakest styles: multi-part questions (hit@5 0.00), leading questions (0.00), and questions with 3-5 relevant articles (low recall). From here on, tuning must use a dev split only and report the held-out test split.

Decision: local `BAAI/bge-m3` embeddings, dense only. Cross-lingual retrieval works without an LLM translation step, so retrieval costs no API tokens. Fusing with BM25 lowered scores, so BM25 stays available (`HUURRAG_RETRIEVAL=hybrid|bm25`) but is not the default. Caveat: 32 items, so one item = 3 percentage points; differences under ~10 points are not meaningful until the verified set of >= 100 items exists, and the final choice must be confirmed on a held-out part of that set.

**Fast retrieval improvements (2026-12-06), all local, ~175 ms per question on CPU.** Labels of 8 items were first updated from the newly loaded law text (before measuring). Tuned on dev, then the test split was run once:

| | dev hit@5 / rec@10 / MRR | test hit@5 / rec@10 / MRR |
|---|---|---|
| bge-m3 dense, passage ranking (before) | 0.82 / 0.69 / 0.69 | - |
| + article scoring (best lid + 0.3 x 2nd lid), fusion per article | 0.82 / 0.73 / 0.71 | 0.79 / 0.61 / 0.55 |
| **+ glossary query expansion + business-premises penalty (default)** | **0.94 / 0.87 / 0.69** | **0.85 / 0.71 / 0.61** |

- *Glossary* (`huurrag/glossary.py`): everyday Dutch/English words -> statutory terms ("borg/deposit" -> "waarborgsom"), searched as an extra query at weight 0.5. *Business penalty*: BW 7:290-7:310 get -0.03 similarity unless the question mentions business premises. Splitting multi-part questions was tried and did not help.
- **Caveat:** the glossary was written by someone who had read all test questions, so the test result may be somewhat optimistic; the dev-test gap (0.94 vs 0.85) is also a sign of tuning to dev. New glossary terms must come from real user questions, not the test set. With 34 items per split, +/- 1 item = 3 points.
- Remaining weak spots: recall on questions with 3-5 relevant articles, informal questions, leading questions.

## D5. Logging and personal data

**Decision.**
- Users are asked in the UI not to share personal data. They will anyway ("my landlord Mr X at Kerkstraat 12..."), so:
- **Raw questions are never stored.** Default mode `redacted`: before writing, e-mail addresses, phone numbers, IBANs, BSN-like numbers, postcodes, street + house number, and self-introduced names are replaced by `[EMAIL]`, `[NAME]`, etc. Legally relevant non-identifying facts (dates, amounts) are kept.
- Also logged: language, role, missing facts, retrieved and cited passage ids, check metrics, warnings, prompt version, model, latency, and a **random session id** (no account, IP or browser id).
- Regex redaction is best effort, so **redacted logs are still treated as personal data** (GDPR): access limited to the project team, used only for quality improvement, **retention 30 days** (deleted automatically at start-up and with `python main.py purge-logs`).
- Modes: `HUURRAG_LOG_MODE=off | metadata | redacted`. Use `metadata` for any public pilot until a DPIA is done.
- Questions are processed by TU Delft's TULIP platform, which runs the model on TU Delft infrastructure. Its logging and retention terms must still be checked before a public launch, and TULIP is meant for research and teaching, so a public service needs separate approval.

## D6. Models and generation settings

- **LLM: TU Delft TULIP** (decided 2026-12-11, replacing Claude), through its OpenAI-compatible API. Endpoint, key and model aliases are set by env vars (`HUURRAG_LLM_BASE_URL`, `HUURRAG_LLM_API_KEY`, `HUURRAG_ANSWER_MODEL`, `HUURRAG_ANALYSIS_MODEL`); TULIP is only reachable on the TU Delft network or via eduVPN. Temperature 0.
- **Citations without a native citation API:** numbered passages and `[P#]` markers (see the requirements table). Every sentence before a marker group is checked separately for coverage, so an uncited sentence in front of a cited one counts as uncited.
- **Analysis JSON:** `response_format` with a JSON schema (guided decoding) when the server accepts it, otherwise the schema in the prompt; the reply is parsed, required keys checked, values normalised (`llm.normalise_analysis`), one retry.
- **Rate limits:** TULIP limits requests per client IP and returns 503 when exceeded; the client retries with exponential backoff (`HUURRAG_LLM_MAX_RETRIES`).
- **Context window:** open models have smaller windows; law text per prompt is capped (`HUURRAG_MAX_CONTEXT_CHARS`), dropping the lowest-ranked articles first.
- **Model changes:** TULIP is in alpha and its alias-to-model mapping can change (announced on its mailing list). Re-run `eval-answers` after any change; earlier answer-quality results were measured with Claude and do not carry over.
- Prompts are versioned (`prompts.PROMPT_VERSION`) and logged with every answer, so eval results can be traced to a prompt version.
