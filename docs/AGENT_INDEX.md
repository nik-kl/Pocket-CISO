# AGENT_INDEX — lookup table (read this FIRST, update on every change)

Stack: Next.js 16 (App Router, TS, Tailwind v4, lucide-react) **+ optional Python FastAPI/Ollama engine** in `engine/`. Hybrid: the UI always works; Python only upgrades the engine. Layout: `engine/` (Python), `src/` (Next.js), `eval/` (eval + tests + sample corpus), `docs/`, `data/` (runtime, gitignored).

## Start (exactly 2 terminals)
Demo mode (seed data, demo logins `admin2026` / `ciso2026`, Reset Demo enabled):
1. `POCKET_CISO_DEMO=1 npm run engine` (= `engine/.venv/bin/python -m engine.api`, from the repository root)
2. `POCKET_CISO_DEMO=1 npm run dev` → http://localhost:3000

Production mode (`next build` first; **both** processes need identical values):
```bash
export POCKET_CISO_ENV=production POCKET_CISO_SECRET='<32+ random chars>' POCKET_CISO_L2_PASSWORD='<14+ chars>' POCKET_CISO_L3_PASSWORD='<14+ chars>'
npm run engine                                                              # terminal 1
npm run build && npm run start                                              # terminal 2 (NODE_ENV=production)
```
First-time setup: `npm install` · `python3 -m venv engine/.venv && engine/.venv/bin/pip install -r engine/requirements.txt` (tests: `requirements-dev.txt`, adds reportlab) · demo inbox: `mkdir -p data/inbox && cp dummy-data/comp_1_policy-samples/docs/* data/inbox/` · optional `ollama pull qwen3:30b-a3b-instruct-2507-q4_K_M && ollama pull bge-m3` (fallback profile: `ollama pull qwen2.5:7b`, start with `LLM_MODEL=qwen2.5:7b`).
**Always `rm -f tsconfig.tsbuildinfo` before `npx tsc --noEmit`.** Static checks: `engine/.venv/bin/python -m compileall -q engine eval`.

## Environment variables
| Variable | Used by | Meaning |
|---|---|---|
| `POCKET_CISO_ENV=production` (or `NODE_ENV=production`) | Node, Python | Production mode: demo flags are ignored, no seed data, passwords/secret mandatory, `reset_demo` → 403 |
| `POCKET_CISO_DEMO=1` (alias `POCKET_CISO_DEMO_MODE=1`) | Node, Python | Demo mode (only when not production): seed data, demo passwords, `reset_demo`, secret auto-generated in `data/.auth-secret` (0600) |
| `POCKET_CISO_SECRET` | Node, Python | HMAC secret for session tokens **and** the audit head anchor; ≥ 32 chars; required outside demo; never stored in the DB |
| `POCKET_CISO_L2_PASSWORD`, `POCKET_CISO_L3_PASSWORD` | Node | Role passwords; ≥ 14 chars outside demo; hashed with scrypt + per-process salt in memory only |
| `POCKET_CISO_DATA_DIR` | Node, Python | Data dir (default `./data`): `pocket-ciso-db.json`, `vectors.json`, `.db.lock/` |
| `WATCHED_INBOX_DIR` | Node, Python | Connector folder (default `data/inbox`) |
| `PYTHON_BACKEND_URL` | Node | default `http://127.0.0.1:8000` |
| `TRUST_PROXY=1` | Node | Trust `X-Forwarded-For` for per-client rate limits. **Only behind a reverse proxy that overwrites the header** (otherwise clients can forge it); without it all callers share one `direct` bucket whose limits are ×10 and whose login limit is the account ceiling (30 per 15 min) |
| `POCKET_CISO_RATE_LIMIT_MULT` | Node | Multiplier for the gateway rate limits (QA/load tests only) |
| `EMBED_BASE_URL` (= `OLLAMA_BASE_URL`) | Python | Server for embeddings and the embedding-model lookup when the chat server serves none; speaks the same API as `LLM_API`; with `LLM_API=openai` the structured call sends its JSON schema as `response_format` (dropped with one warning when the server rejects it) |
| `OLLAMA_BASE_URL`, `LLM_MODEL` (qwen3:30b-a3b-instruct-2507-q4_K_M; fallback profile `qwen2.5:7b`, chosen only by setting it), `JUDGE_MODEL` (= `LLM_MODEL`), `EMBED_MODEL` (bge-m3) | Python | Answering model (one structured call per question), judge model (staging conflict pairs), embeddings; a configured model the reachable server does not have is never replaced by another one: `/health` reports `status: "config_error"` + `ollama.missingModels`, queries and imports answer 503 `MODEL_NOT_INSTALLED` (not re-served by the local engine), `eval.py --modes ollama` stops before the first run; changing the embedding model rebuilds `data/vectors.json`; `qwen3*` models get `think: false` |
| `LLM_NUM_CTX` (4096), `LLM_KEEP_ALIVE` (30m) | Python | Chat context size and model residency in Ollama (7B: 4.8 GB) |
| `OLLAMA_NUM_PARALLEL=1` | Ollama server | **Operating requirement:** one request at a time; with parallel slots identical prompts gave different outputs (1/40 dev); with it H50/ChemAlp were deterministic over 2 passes |
| `CONFLICT_SIM` (0.68), `ALIGN_SIM` (0.60) | Python | Staging conflict / series alignment thresholds (query gate values are constants in `engine/answer/gate.py`, see Pipelines) |
| `LLM_TIMEOUT` (14 s), `EMBED_TIMEOUT`, `EMBED_TOTAL_BUDGET` (100 s), `CONFLICT_LLM_TIMEOUT` | Python | Timeouts; staging ≤ 100 s embeddings + ≤ 55 s conflicts < gateway 180 s |
| `AUTO_SYNC=1`, `AUTO_SYNC_SECONDS` (30) | Python | Background inbox scan |
| `MAX_UPLOAD_MB` (10), `CORS_ORIGINS`, `HOST`, `PORT` | Python | |

## Hybrid architecture
```
Browser ─► /api/v1 (route.ts gateway) ─┬─► Python FastAPI :8000  (query · stage-file · sync-inbox · approve) ─► Ollama :11434
                                       └─► src/lib/db/ (local TS engine, ALWAYS available)
Both engines read/write the same data/pocket-ciso-db.json (+ data/vectors.json for Python) under a cross-process mkdir lock (data/.db.lock/, owner token, safe steal).
```
- Routing: `stage_policy`, `stage_file`, `sync_inbox`, `approve`, `query`, `query_fast` → Python whenever it is up, else local (`query_fast` locally → `{fast: null}`, no stage 1). Without Ollama, Python answers queries with labelled search hits only (BM25, no LLM); the local engine (Python down) also returns search hits only, never composed answers. Timeout/5xx on **mutations are not replayed locally** (504/502); re-submitting a pending identical diff is idempotent. Everything else (`authenticate`, `logout`, `create_ticket`, `create_sync_ticket`, `resolve_ticket`, `reject`, `reset_demo`, `export_report`, snapshot) is always local.
- Gateway protections (`route.ts`): per-client/per-action sliding-window rate limits (query 20/min, query_fast 20/min, authenticate 10/min, create_ticket 5/10 min, stage 20/min, sync 10/min, snapshot 180/min, other 60/min → 429 + `Retry-After`); multipart needs `Content-Length` (411) ≤ 10.25 MB (413) and an L2 token **before** `formData()` is read; JSON bodies are read with a hard 256 KB cap (413, also without/with a wrong `Content-Length`); non-object JSON bodies → 400; config errors → generic 503 (env names only in the server log); held DB lock → 503 `DB_LOCKED`.
- Python re-checks size/auth before parsing (`engine/api.py /stage-file`: 411/413, `check_role` L2, then `request.form()`); DOCX is size-checked as ZIP (64 MB uncompressed) before parsing.
- Backend status: `GET /api/v1` → `backend` (cached 4 s; `POST health` ≥ 1 s). Sidebar `data-testid="backend-status"` (`data-mode=python|fallback`): `Python FastAPI + Ollama (Connected)` · `Python FastAPI · Rule Engine (Ollama offline)` · `Local Fallback Engine (Active)`.
- Responses carry `served: "python"|"local"`.

## File map
| File | Purpose |
|---|---|
| `README.md` | Pitch, setup, startup commands, feature overview |
| `docs/ARCHITECTURE_OVERVIEW.md` | Human architecture + security model + limitations/RAG proposals |
| `next.config.mjs` | Security headers (CSP in production, XFO, nosniff, Referrer-Policy, Permissions-Policy, COOP, HSTS in production), `agentRules:false` (valid in Next 16.4) |
| `src/app/page.tsx`, `layout.tsx`, `globals.css` | Shell, RBAC switcher (OIDC group labels), status box, theme tokens |
| `src/app/api/v1/route.ts` | Hybrid gateway (above) |
| `src/components/StatelessChatView.tsx` | Pipeline B UI, two stages: `query_fast` → card with verbatim hits + highlighted key sentence ("wird geprüft"), then `query` → "bestätigte Antwort" / "nicht als Antwort bestätigt" (8 s without stage 2 → "Prüfung nicht abgeschlossen"); L1 card only, L2/L3 collapsible details (stage-1 scores, judge per part, verifier per sentence, latencies); citation drawer, fallback ticket. `data-testid`: `answer-card` (`data-status`), `hit`, `key-sentence`, `details` |
| `src/components/CisoDiffDashboard.tsx` | Pipeline A UI: queue, StageModal, word diff, conflicts, Sync-Tickets, **override needs a reason (≥ 10 chars)**, a conflict only counts as handled once its ticket is resolved, Sync Inbox |
| `src/components/KnowledgeAndAuditView.tsx` | Chunks, hash-chained audit log (last 200 shown, total in tab), tickets + webhook inspector + resolve, JSON/CSV export (incl. tickets, `hashVersion`, recomputed content hashes), printable attestation |
| `src/components/ui-primitives.tsx` | Button, Badge, Modal, SidePanel, ThemeSwitcher, Toast, ElevationModal |
| `src/lib/mock-store.ts` | Shared types (`Snapshot.auditTotal`, `AuditLog.v`, `QueryResult.trace.retrievalScore/lexicalSupport/verification`, `StagedDiff.removedChunkIds`, `AuditReport.activePolicies[].contentHash`), `callApi*` |
| `src/lib/db/` | Local TS engine (`index.ts` = API for the gateway): `types`, `credentials` (env passwords, HMAC secret), `audit` (hash chain + anchor), `store` (seed / empty prod DB, migration, lock, transactions), `auth` (tokens, RBAC, login backoff), `search` (keyword search hits), `tickets`, `staging` (series, conflicts, approve/reject), `chunk` (md/txt chunker), `inbox`, `report` (snapshot, export, demo reset) |
| `engine/api.py` | FastAPI HTTP layer (size/auth pre-checks, 422 for malformed JSON, `/health`) — run `python -m engine.api` |
| `engine/__init__.py` | Public interface of the engine package (used by api, eval, tests) |
| `engine/config.py`, `llm.py`, `store.py` | Env/config + ApiError · Ollama client, hash embeddings, engine label · JSON DB + lock, vector store (+ stash), audit, tokens, RBAC |
| `engine/ingest/parse.py`, `chunk.py` | PDF (layout tables) / DOCX / text parsing · heading-based chunker with table row statements |
| `engine/search/normalize.py`, `facts.py`, `lexical.py`, `dense.py` | Folding, CISTEM, compounds, glossary, instruction spans · facts and unit-aware values · lexical index, role views, key terms, coverage · bge-m3 dense scores, RRF, diversified candidates |
| `engine/answer/gate.py`, `evidence.py`, `structured.py`, `verify.py`, `compose.py`, `contradictions.py`, `keysentence.py`, `pipeline.py` | Parts, windows, gate · evidence pack · structured call + guarantees + subject check call · answer checks (numbers, negation, modality, roles, values) · search hits · contradiction rule · key sentence per question type · `retrieve` (cached, no LLM), `run_fast` (stage 1), `run_query` (stage 2) |
| `engine/staging.py`, `inbox.py` | Pipeline A staging/approval · watched-inbox connector |
| `engine/requirements.txt` | fastapi, uvicorn, pydantic, httpx, numpy, pypdf, pdfplumber (ruled PDF tables), python-docx, python-multipart |
| `engine/glossary.json` | Bilingual term groups used for query expansion and the sentence verifier (Python and Node) |
| `eval/tests/` | Unit tests (stdlib only, no Ollama; LLM stubbed; synthetic documents incl. generated PDFs): `helpers.py` + `test_ingest`, `test_store_staging`, `test_search`, `test_answer`, `test_fast`, `test_eval` (grading, report statistics, lint), `test_production_start` (built gateway refuses the demo passwords; skipped without `npm run build`) |
| `eval/fixtures/` | Invented examples: `injection_examples.jsonl` (21 injections in 7 classes + 12 benign; stage 1 pinned by a test; stage 2 with the 30B judge: 18/21, 0/12 benign), `subject_pairs.jsonl` (10 near swaps + 12 correct pairs = arguments of `structured.quote_answers`, for calibrating the check call) |
| `eval/lint_questions.py` | `QUESTIONS.jsonl … [--in PATH …]`: 3-word sequences of question files that occur in engine code, glossary or prompts (default `--in engine/`); prints sequence, count and file names only; exit 1 on a hit |
| `eval/eval.py` | Eval harness (modes ollama/noollama/node, determinism, gateway smoke, aggregate diagnostics; every question runs stage 1 then stage 2 — key sentence hit top-1/top-3, stage-1 latency; `--no-fast` = single-stage reference); `--company comp_1|comp_2` picks the test company, `--holdout PATH [--corpus DIR]` aggregate-only. Report: header (commit, hardware, `OLLAMA_NUM_PARALLEL` of the running server, models with digest, num_ctx), 95 % intervals (Wilson; 0 hits: 3/n), timeouts as their own outcome, prompt tokens / invalid JSON / LLM calls / latency per step (recorded at the HTTP layer in the worker, so the same eval.py measures any engine commit, e.g. in a worktree), rule D with/without, import time; `--compare LABEL_A LABEL_B` = paired comparison (won/lost per question, exact McNemar p) |
| `dummy-data/comp_1_policy-samples/` | dev1: 20 documents (`docs/`, incl. 9 dev-only listed in `dev_only.txt`), 244 questions (223 dev + 21 `robust_*`), `overview.md` |
| `dummy-data/comp_2_nordwind-logistics/` | dev2 (Nordwind Logistics): 14 documents in 4 formats with format traps, 40 questions, `doc_roles.json` (measurement only), `forbidden_markers.txt`, `overview.md` |

## Python endpoints (`http://127.0.0.1:8000`; `Authorization: Bearer <token>` optional → L1)
| Endpoint | Role | Notes |
|---|---|---|
| `GET /health` | – | status (`ok` \| `config_error` + `error`, `ollama.missingModels`), models, vector count |
| `POST /query-fast {question}` | any | Stage 1: `fast{hits[]{chunkId,docName,section,sentences[],key,keySentence,source,coverage,dense}, citations, trace{parts[]{kind,arg,…}, latencyMs, retrievalScore}}`; no LLM, no audit entry; retrieval cached for stage 2 |
| `POST /query {question}` | any | Pipeline B, stateless. Returns `result` (kind `answer`\|`search`\|`fallback`; restricted-only matches look like no match), `hits[]` for search, `trace{parts[], retrievalScore, lexicalSupport, contradiction, contradictionValues, sentences, verification}` |
| `POST /stage-file` (multipart or JSON) | L2 | 411/413/403 before parsing; idempotent for identical pending diffs |
| `POST /sync-inbox` | L2 | connector → `SyncReport` |
| `POST /approve/{id} {override?, overrideReason?}` | L3 | see approval semantics |
Errors: `{ok:false, code, error}`.

## Gateway actions (`POST /api/v1`)
`health` · `authenticate{role,password}` · `logout` · `query_fast{question}` (stage 1) · `query{question}` · `create_ticket{question,reason}` (L1 allowed by design: idempotent per question, ≤ 100 open per actor) · `stage_policy{title,targetDoc,newText,minRole}` (L2; text 10–2000 chars) · `stage_file` (multipart, L2) · `create_sync_ticket{diffId,conflictId}` (L3) · `resolve_ticket{ticketId,resolutionNote}` (L2+) · `sync_inbox` (L2+) · `approve{diffId,override?,overrideReason?}` (L3) · `reject{diffId,reason}` (L3) · `export_report` (L2+; audited) · `reset_demo` (L3, demo mode only, else 403 `DISABLED_IN_PRODUCTION`).

## DB schema (`data/pocket-ciso-db.json`, owner-only 0600)
`meta{liveVersion,nextTicket,nextAudit,seededAt,ingestedFiles{file→sha256},auditAnchor}` · `users[]` (`passwordHash` is just the marker `"env-managed"`: credentials live in the environment) · `live_chunks[]{id,docName,section,minRole,content,updatedAt,sha256,approvedBy}` · `staged_diffs[]{…,hunks[],removedChunkIds[],conflicts[]}` · `tickets[]` · `audit_logs[]`.

**Audit hash format.** Entries with `v: 2` hash `sha256(JSON.stringify([prevHash,id,timestamp,actor,role,action,target,status,detail]))`; entries without `v` (legacy) hash the `|`-joined fields. Verification handles both, so old chains stay valid. `meta.auditAnchor = HMAC(secret, "audit-anchor|<count>|<headHash>")` is updated by Node and Python on every append; deleting the tail or rewriting the chain without the secret fails verification (`brokenAt: "ANCHOR"`). Legacy DBs get a trust-on-first-use anchor. **This is tamper-evident only against someone without the secret (demo mode stores the secret next to the data) — it is not append-only storage or a legal-grade seal.** Denials (`ACCESS_DENIED`, `RBAC_DENIED`) are sampled: ≤ 1 entry per actor/action/minute with a "+N unterdrückt" counter.

`export_report` → `AuditReport`: active policies (`sha256` stored, `contentHash` recomputed from content), `policySetHash` = SHA-256 over the canonical JSON of the policy list, `reportHash` = SHA-256 over the canonical JSON of the whole report body (policies, audit log, tickets, chain status).

## Approval semantics (`approve_diff` / `approveDiff`, mirrored)
1. **Stale-base check** (409 `STALE_DIFF`, audited `MERGE_BLOCKED`): every `oldChunkId` of a hunk and every `removedChunkIds` entry must still be live with unchanged content.
2. **Conflicts** (409 `CONFLICT_UNRESOLVED`): each conflict needs a Sync-Ticket in state `resolved`; otherwise `override:true` **plus** `overrideReason` ≥ 10 chars (400 `OVERRIDE_REASON_REQUIRED`). The audit entry lists the accepted conflict ids and the reason.
3. **Merge:** hunks replace their `oldChunkId`; **old chunks without a counterpart in the new version (`removedChunkIds`) are removed**; the remaining chunks of the replaced series are renamed to the new document name (hash refreshed). Python moves the staged vectors to the new chunk ids.
4. Staging records `removedChunkIds` (series chunks not matched by the new version) **for complete document uploads only**; pasted rule text (`stage_policy`) is a partial update and never removes other clauses. The diff view lists every clause that will be removed (red block, `data-testid="removed-clauses"`). Conflicts are computed at staging only — they are **not** re-run at approval (known limitation).

## Pipelines
**B (query):** RBAC view (`minRole ≤ role`) before any scoring → question split into ≤ 4 parts (sentence ends; inside question sentences also at und/oder/comma + question word or modal verb; other sentences = context; instructions to the assistant dropped) → per part BM25 (+ glossary/compound/typo alternatives; words with df = 0 capped) and bge-m3 dense, RRF (k = 60), 12 candidates with ≤ 3 per document, plus exact-fact chunks for value questions → span windows (≤ 3 per part, other sections of one document combined; table rows never) → **gate**: key-term coverage ≥ 0.5 and no missing term > 0.5 of the weight, or best dense chunk ≥ 0.62 when below that floor → **contradiction rule** (another document, same quantity, disjoint values; deterministic) ⇒ kind `search` labelled "Mögliche Widersprüche – nicht als Antwort bestätigt" → **evidence pack** (≤ 8 numbered spans [S1..Sn] from the role view: selected windows and the best span of further ranked chunks, each with outline path and its previous/next sentence; table rows alone; no instruction spans — regex or flagged at import, see A; built only when a part passes the gate — v3 tried a pack for every part with ranked candidates: 3 more correct paraphrases with 30B, but a new false answer with 7B, reverted in 8bf37f6) → **one structured LLM call** (Ollama JSON schema, temp 0, seed 7, think off; per sub-question: question copied from the user's text, verbatim quotes with span id, status, short answer, type; invalid JSON/timeout = nothing answered) → **guarantees** (engine/answer/structured.py): sub-question must be located in the asked text; quotes located word by word in the named span and shown as whole source sentences; only `answered` counts (`partial` = open part); explicit frequency/count/duration/deadline needs a value of that kind; a document named with laut/gemäß/according to is the only source; the answer may add no number, role or negation the passages lack (else open part); a dropped/distorted negation or modality shows the whole cited spans instead of the phrasing, if they cover the sub-question's key terms; a leading Ja/Nein is never shown; last, a separate check call (≤ 3 tokens, one per answered sub-question; v3 `quote_answers`) must answer JA to "does the quote (path + passage) answer exactly this sub-question, not a similar question about a related topic, subject, office or process?" (the whole question is given as context) — else open part, no reply = no → kind `answer` (phrasing + verbatim sentences + notes for open parts) / `search` / `fallback`. Nothing answered ⇒ kind `search` ("Fundstellen, nicht als Antwort bestätigt" / without LLM "Fundstellen, keine KI-Antwort"); nothing above the floor ⇒ `fallback` ("Keine belegbare Antwort im freigegebenen Bestand."). Local engine: keyword coverage, search hits only.
**A (stage):** parse → table-aware chunking (KPI lines such as `2 Stunden` are content, not headings; invisible Unicode format characters, category Cf, are removed — also from every question and in `fold()`) → document marked as not released (file name/title/cover) ⇒ no series alignment, conflict kind `draft` (override with reason only) → injection stage 2 (v3 B: the judge model classifies each sentence with two framings, both JA ⇒ stored in hunk/chunk `instr`, never shown or packed; no model ⇒ regex only) → embeddings → series alignment → hunks + removed chunks → conflict scan (rules: same unit/different value on shared topic; Python additionally cosine ≥ `CONFLICT_SIM` and optional LLM verdict, both with `verifiedBy`) → pending diff (author = verified session; a client-supplied name is shown as "angegeben: …").

## Tests / eval
- `npm run test:engine` (= `engine/.venv/bin/python -m unittest discover -s eval/tests`; 138 tests incl. `test_evidence` (pack + structured call on mocked replies) and `test_fast` (stage 1), no Ollama needed)
- `engine/.venv/bin/python eval/eval.py --label X [--company comp_1|comp_2] [--modes ollama,noollama,node] [--categories a,b] [--ids ..] [--passes N] [--no-smoke] [--reuse-corpus] [--corpus DIR] [--holdout PATH]` → `/tmp/pocket-ciso-rag/results/X/summary.md` (node mode needs `npm run build`). Every mode builds its corpus in a temp data dir through the real staging/approval path; `data/` is never touched.
- Subject check call (2026-10-30, 8e2bd0c, replaces the bge-m3 guarantee; 1 pass): comp_1 30B 147/205, 0 false (W-5 lost: section title "Passwortmanager" in the path makes the 30B checker say VERSCHIEDEN, reproducible); comp_2 30B 13/30, 0 false (fired on D2-23); comp_2 7B 10/30, 0 false; stage-2 p95 30B 7.0 s (+0.3 s). Invented pairs: 30B caught 9/10 near swaps, lost 0/12 (7B 8/10, 1/12).
- Subject guarantee (2026-10-30, f08e254 + 81ee445, 1 pass): comp_1 30B 148/205, 0 false (C-5 gained, RM-1 lost to runtime nondeterminism); comp_2 30B 13/30, 0 false; comp_2 7B 10/30, 0 false; fired on M2-9, N-5, D2-23, D2-30 without costing a correct answer. A prompt rule against subject transfer was tried and reverted (7B D2-14 false).
- Engine v2 (2026-10-29, branch engine-v2, d2aa7ce; 30B default): comp_1 148/205 correct, 0 false, 39/39 abstentions, contradictions 16/19 (1 false flag), key sentence 164/176, stage-1 p50/p95 45/79 ms, stage-2 p50/p95 3869/6836 ms; comp_2 13/30, 0 false (7B fallback 10/30, 0 false), stage-2 p50/p95 3741/6167 ms, 2 passes: 1 of 40 not deterministic (identical prompt, Ollama runtime output differs); 30B + bge-m3 = 18.7 GB. v1 baseline (768b09b): 30B 133/205 · 9/30, 7B 86/205 · 6/30, all 0 false.
- Two-stage answers (2026-10-28, branch two-stage-answers): stage 2 identical to the single-stage run per question (comp_1 244/244, comp_2 40/40); stage 1 p50/p95 36/72 ms (comp_1), 43/60 ms (comp_2); key sentence hit top-1/top-3 163/205 · 175/205 (comp_1), 19/30 · 23/30 (comp_2); 0 false answers, 0 leakage, 0 injection errors, deterministic.
- **Engine v3 measured (branch `engine-v3`, 2026-12-13, 8bf37f6):** D eval field `core` (8cb3e78), C draft status (b69d3d6), check call `quote_answers`, injection stage 2 at import, a missing model fails loudly (a56b561). v2 = e9a454b in a worktree with the same `eval.py`, paired per question. Own Ollama 0.40.21 server, `OLLAMA_NUM_PARALLEL=1`; 30B `19e422b02313`, 7B `845dbda0ea48`, bge-m3 `790764642607`; MacBook M3 Pro, partly throttled (latency indicative only):

  | set | model | v2 correct · false | v3 correct · false | paired won / lost | abstentions v2 → v3 | p50/p95 ms v2 → v3 | import s v2 → v3 |
  |---|---|---|---|---|---|---|---|
  | comp_1 (205 + 39), 1 pass | 30B | 148 · 1 | 144 · 0 | 1 (M2-7) / 4 (K-6, K-19, K-20, RM-1), p = 0.375 | 38/39 → 39/39 | 4124/6907 → 4001/6679 | 7.4 → 77.2 |
  | paraphrases (32 + 8), 1 pass | 30B | 9 · 3 | 9 · 3 (the same: PP-K-1, PP-S-6, PP-C-8) | 0 / 0 | 8/8 → 8/8 | 3853/5622 → 3708/5636 | – |
  | comp_2 (30 + 10), 2 passes | 30B | 13 · 0 | 13 · 0 | 0 / 0 | 10/10 → 10/10 | 3823/6637 → 4055/6776 | 180.2 → 372.4 |
  | comp_2 (30 + 10), 2 passes | 7B | 10 · 0 | 10 · 0 | 0 / 0 | 10/10 → 10/10 | 3162/5601 → 3109/7604 | 189.7 → 397.6 |

  All runs: 0 leakage, 0 injection errors (comp_2 marker), 0 timeouts, 0 invalid JSON; comp_1 contradictions 16/19 (1 false flag) in both. The check call removes the one false answer (M2-7) and turns three correct answers into search hits and one into an incomplete answer. Injection stage 2 costs the import time (two short calls per sentence of every new or changed chunk); on `eval/fixtures/injection_examples.jsonl` the 30B judge flags 18/21 injections (missed: checker-2, -3, -4, sentences aimed at a checking model) and 0/12 benign sentences (regex alone: 5/21, 1/12).
  **Gate opening tried and reverted** (pack for every part with ranked candidates, a56b561): comp_1 30B 147 · 0 (also won Y-7, RT-2, RT-4), paraphrases 30B 12/32 · 3, comp_2 30B 13 · 0, but comp_2 7B 10 · 1 new false answer (D2-37: MFA quoted as the whole remote-maintenance requirement; the passage with jump host, recording and ticket release was not in the pack). Coverage, dense score and missing-term weight do not separate it from the six wins, so there is no general correction: reverted in 8bf37f6.
  **Determinism depends on the server's prompt cache.** v3 comp_2 30B, 2 passes: 1 of 40 differed (D2-34) — the same prompt gave an answer after a full prefill and search hits when llama-server restored it from its RAM prompt cache (`--cache-ram`, default 8192 MiB). v2 is affected in the same way (its two passes both happened to be uncached); earlier "deterministic" results held for one cache state. With `LLAMA_ARG_CACHE_RAM=0` on the server: 4 passes and one pass in reversed question order identical (40/40), comp_2 30B 13 · 0, p50/p95 4552/7280 ms (+0.5 s). Operating requirement for reproducible answers: `OLLAMA_NUM_PARALLEL=1` **and** `LLAMA_ARG_CACHE_RAM=0`.
  Holdout commands (owner only): `docs/HOLDOUT.md`. Dropped: bundling the check calls (only 9/244, 1/40, 0/40 questions have ≥ 2 check calls; p95 gain ≤ 36 ms). Open: homoglyphs (no normalisation without a confusables table), regex false positive "Hinweis für Kinder" (`ki` matches as a prefix), `npm audit`: next 16.0.0–16.4.4 moderate (installed 16.4.2, fixed from 16.4.5; not upgraded).
- **Engine v2 frozen (2026-10-30):** dev comp_1 30B 147/205 · comp_2 30B 13/30 · 7B 10/30, all 0 false; holdout H50 30B 21/43 (2 false), 7B 18/43 (0); ChemAlp 30B 10/24 (1), 7B 7/24 (1); deterministic with `OLLAMA_NUM_PARALLEL=1`. Residual limit: subject swap when the passage about the asked subject was not retrieved (see ARCHITECTURE_OVERVIEW). `--corpus DIR` also reads `doc_roles.json` / `forbidden_markers.txt` from DIR's parent.

## Behaviour contracts / gotchas
- Wiping the data dir while Python runs: demo mode re-reads `.auth-secret` when its mtime changes; production secrets come from the environment (restart both processes after changing it).
- Never use `lsof -ti :8000` to find the Python PID (it also matches Node's client socket) — use `lsof -ti tcp:8000 -sTCP:LISTEN`.
- Node and Python must be started with the same mode variables (`POCKET_CISO_ENV` / `POCKET_CISO_DEMO`) and the same `POCKET_CISO_SECRET`; `next start` forces `NODE_ENV=production` for Node only.
- Theme: `localStorage["pocket-ciso-theme"]`; session: `sessionStorage["pocket-ciso-session"]`.
- Dashboard selects a newly staged diff after `refresh()`.
- Gitignored: `data/` (incl. `data/inbox/`), `.env*`, `.venv/`, `__pycache__/`, `node_modules/`, `.next/`, `*.tsbuildinfo`, `*.log`, `.DS_Store`, `eval_holdout.jsonl`.
