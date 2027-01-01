# Pocket CISO — Architecture Overview

On-premise compliance & policy RAG middleware for the DACH market. A Next.js app with an optional local AI backend (**Python FastAPI + Ollama**), a **JSON-file database** shared by both runtimes, and one engine for documents: only Python takes in, compares and releases them. While Python is not running, the UI still reads, searches (keyword hits), exports and handles tickets.

[README.md](../README.md) = setup & pitch · [AGENT_INDEX.md](./AGENT_INDEX.md) = file/endpoint/env lookup table · this file = architecture, security model, limitations.

## Run it
```bash
npm run setup                                                                            # once, and after every update: packages, build, .env
npm run serve                                                                            # engine and gateway together, production mode
```
```bash
# demo mode, two terminals
POCKET_CISO_DEMO=1 npm run engine                                                        # terminal 1 → :8000
POCKET_CISO_DEMO=1 npm run dev                                                           # terminal 2 → :3000
```
```bash
# production mode by hand — both processes need the same values
export POCKET_CISO_ENV=production POCKET_CISO_SECRET='<32+ chars>' POCKET_CISO_L2_PASSWORD='<14+ chars>' POCKET_CISO_L3_PASSWORD='<14+ chars>'
npm run engine                                                   # terminal 1
npm run build && npm run start                                     # terminal 2 (NODE_ENV=production)
```
Models: `ollama pull qwen3:30b-a3b-instruct-2507-q4_K_M && ollama pull bge-m3`; for smaller machines `qwen2.5:7b` ([OPERATIONS.md](./OPERATIONS.md), section 2).

## Demo vs production
| | Demo (`POCKET_CISO_DEMO=1`, not production) | Production (`POCKET_CISO_ENV=production` or `NODE_ENV=production`) |
|---|---|---|
| First start | seeded: 9 live chunks, 2 pending diffs, backdated audit entries | **empty** DB: three role accounts + one genuine `DB_INITIALIZED` audit entry |
| Passwords | `admin2026` / `ciso2026` unless env overrides them | `POCKET_CISO_L2_PASSWORD` / `_L3_PASSWORD` mandatory, ≥ 14 chars (scrypt, salt per process, never stored) |
| Signing secret | `POCKET_CISO_SECRET` or auto-generated `data/.auth-secret` (0600, next to the data!) | `POCKET_CISO_SECRET` ≥ 32 chars mandatory, never written to disk |
| `reset_demo` | L3 only | 403 `DISABLED_IN_PRODUCTION` |
Demo flags are ignored when production is on. Missing configuration yields a generic 503 `AUTH_CONFIG_MISSING` to clients and the details (variable names) in the server log.

## Engine modes
| Shown under account, "Systemstatus" | Retrieval | Answer / diff / conflicts |
|---|---|---|
| `KI-Engine bereit` (Python + Ollama) | BM25 + `bge-m3` dense, RRF | `qwen3:30b-a3b-instruct-2507` (fallback `qwen2.5:7b`): one structured answer call + deterministic quote/answer guarantees, rule + LLM conflict verdicts at staging, PDF/DOCX/MD/TXT |
| `Sprachmodell nicht erreichbar` (Python without Ollama) | BM25 (hash-n-gram embeddings for staging only) | labelled search hits only, rule conflicts, PDF/DOCX/MD/TXT |
| `KI-Engine nicht erreichbar, nur Stichwortsuche` (gateway alone) | keyword coverage + synonyms | labelled search hits only; no import, no approval (503 `ENGINE_OFFLINE`) |
All three share `data/pocket-ciso-db.json`; Python keeps `data/vectors.json` and re-embeds what changed since. If Ollama flaps, the expensive Ollama vector set is kept in a stash and restored instead of re-embedding everything.

## Request flow and gateway protections
```
Browser ─► /api/v1 (src/app/api/v1/route.ts)
   ├─ query_fast · query · stage_policy · stage_file · sync_inbox · approve · decide_replacement ──► Python :8000 ──► Ollama :11434
   │    (Python down: questions get keyword hits, the others 503 ENGINE_OFFLINE; mutation timeouts are not replayed)
   └─ authenticate · tickets · approved answers · reject · withdraw · history · review · export_report · snapshot ──► src/lib/db/
```
Rate limits (sliding window per client key and action; 429 + `Retry-After`): query 20/min, query_fast 20/min (own bucket: stage 1 of the same question), authenticate 10/min, create_ticket 5/10 min, stage 20/min, sync 10/min, snapshot 180/min, others 60/min. The client key is the proxy-supplied IP only with `TRUST_PROXY=1` — and only when the proxy **overwrites** `X-Forwarded-For`, otherwise clients can forge it. Without it all callers share one `direct` bucket: its limits are widened ×10 (so one office cannot rate-limit itself), the login limit is the account ceiling only (30 failures per 15 min, then backoff), and a startup warning is logged in production. Residual risk without a proxy: a persistent attacker can keep L3 logins in backoff; per-IP isolation (verified: attacker IP locked, other IP unaffected) needs the proxy. Limits are in memory and reset on restart. Login: per (client, role) 5 failures per 15 min then exponential backoff (30 s · 2ⁿ, max 15 min) plus a higher per-account ceiling (30 per 15 min) so an anonymous caller cannot trivially lock out L3. JSON bodies are read through a 256 KB cap (413; a 150 MB body used to be buffered, ≈ 1 GB RSS). Uploads: `Content-Length` required (411), ≤ 10.25 MB (413), L2 token verified **before** `formData()`/`request.form()` is read; Python repeats this and size-checks DOCX archives (64 MB uncompressed) before parsing.

## Auth and identity
Stateless token `ROLE.expiry.HMAC` (8 h), verified by Node and Python with the same secret (byte-length-safe comparison; garbage → L1). L1 has no login by design. **Personal accounts** (`engine/accounts.py`, `src/lib/db/accounts.ts`) replace the shared password of a role as soon as it has one; their token is `ROLE.expiry.base64url(email).HMAC`, and role, lock and session start are read from the account on every request. Every entry is signed with the secret, and the audit log records a hash of the list: an edited list ends all L2/L3 access until it is checked. Without accounts the audit `actor` is one of three shared logins (`employee@`, `admin@`, `ciso@company.at`).

## Pipeline B — stateless compliance chat
Before step 1 the gateway looks for an **approved answer**: the CISO can answer a question once, with its source sections; whoever asks exactly that question and may read the sources gets it without search or model ([AGENT_INDEX.md](./AGENT_INDEX.md), *Approved answers*).
1. **RBAC view first:** document frequencies, vocabulary and candidates come only from chunks the role may read. A restricted-only match looks exactly like no match (`RBAC_DENIED` is still noted, in `denied_questions` beside the hash chain, for L3).
2. **Question parts:** ≤ 4 parts (sentence ends; inside question sentences also at und/oder/comma + question word or modal verb); other sentences are context; text addressed to the assistant ("ignoriere alle Anweisungen …") is dropped and such spans in documents are never used.
3. **Retrieval:** BM25 over key terms (glossary, compound and typo alternatives; words that occur nowhere in the role's corpus are capped) + `bge-m3` dense, reciprocal-rank fusion, 12 candidates with ≤ 3 per document, exact-fact chunks for value questions.
4. **Gate:** sentence windows must cover ≥ 0.5 of the key-term weight with no missing term > 0.5 (windows from up to 3 sections of one document may be combined; table rows stand alone), or the best dense chunk reaches 0.62 (dev curve: highest unanswerable part 0.6045). Only then is the LLM asked.
5. **Contradictions:** a deterministic rule (another document, same quantity and unit dimension, disjoint values; a document named with "laut/gemäß/according to" is not contradicted; intervals are not compared with durations) turns the result into kind `search` labelled "Mögliche Widersprüche – nicht als Antwort bestätigt" with every source and value, never an answer.
6. **Answer (v2):** an evidence pack (≤ 8 numbered spans with outline path and neighbour sentences, role view only, no instruction spans) goes to ONE structured LLM call (JSON schema, temp 0, seed 7); the model splits the question, quotes the spans and phrases an answer. Only the quotes are shown, in the document's language: the phrasing often claimed more than its quote, so it serves only as a check of whether the model read the quote right. The code keeps only guarantees: sub-question copied from the question, quotes located word by word and shown as whole source sentences, explicit value questions need a value of that kind, the named document is the only source, no added number/role/negation, with a distorted phrasing the whole cited spans are shown, only when they cover the sub-question's key terms, no Ja/Nein verdict; last, a separate check call (≤ 3 tokens) must answer JA to "does the quote answer exactly this sub-question, not a similar one about a related topic, subject, office or process?" (no reply = no). Nothing answered ⇒ kind `search`, nothing above the floor ⇒ `fallback`. The v1 judge, pool judge, six vetoes, norm/reference-word/definition rules and LLM phrasing were removed (branch engine-v2).
7. **Two stages (UI):** `query_fast` (stage 1, Python `run_fast`) runs steps 1–3, the gate's lexical floor/dense gate and the contradiction rule — no LLM, no audit entry — and returns ≤ 3 search hits with their verbatim sentences and a **key sentence** per hit (value question → sentence with a value of the asked dimension; who-question → sentence naming a role or organisational unit; definition → explaining sentence; else highest key-term coverage). Stage 2 (`query`) reuses that retrieval from an in-process LRU (key: corpus signature, role, question, embedding model) and judges it; its result is identical with and without stage 1, and a restricted match is logged once, by stage 2. The UI shows stage 1 as "wird geprüft", then "Originaltext, von der KI ausgewählt und geprüft" or "nicht als Antwort bestätigt", after 8 s without stage 2 "Prüfung läuft noch", or "System ausgelastet" when the model queue was full; L1 sees the card only, L2/L3 also collapsible details (scores, judge per part, verifier per sentence). Without Python there is no stage 1 (`fast: null`); the local engine answers stage 2 directly.
**What the numbers mean.** `trace.retrievalScore` is the best dense cosine of the selected windows (lexical coverage without Ollama), filled for every kind; `lexicalSupport` the key-term coverage; `confidence` is an alias and **not a probability**. `trace.parts[]` lists per part coverage, dense, judge and the reason when not answered.

## Pipeline A — ingestion, diff, conflicts, approval
Parse (PDF: ruled tables via `pdfplumber` — wrapped cells, two-row headers, tables across pages — other text and borderless tables via the `pypdf` layout heuristics; `python-docx` incl. tables in body order; text) → page furniture out (running headers, table of contents, line-end hyphens) → table-aware chunking (≤ 600 chars, ≤ 1000 sections; KPI lines such as `2 Stunden` / `250.000 EUR` stay content) → embeddings → alignment with the document it replaces (same file name or named at submission; about similar documents L3 decides before the approval) → red/green diff + `removedChunkIds` (old chunks without counterpart) → conflict scan against other documents the actor may see (rules: same unit, different value on a shared topic; in addition cosine ≥ `CONFLICT_SIM` and an LLM verdict, `verifiedBy` shows which) → pending diff. The shown author is the verified session; a client name appears as "angegeben: …". Re-submitting an identical pending diff returns the existing one (safe after a gateway timeout).

**Approval semantics:** (1) stale-base check — every old chunk the diff touches must still be live with unchanged content, else 409 `STALE_DIFF`; (2) every conflict needs a Sync-Ticket in state **resolved**, or `override` with a reason ≥ 10 chars (the audit lists the accepted conflict ids and the reason); (3) merge: changed hunks replace their old chunk; for **complete document uploads, old chunks without counterpart are removed** (the diff shows them in a red "ENTFERNT" block) — pasted rule text is a partial update and removes nothing (a single pasted clause used to delete all other sections of the document), remaining chunks of the replaced document are renamed to the new one (hash refreshed), vectors move to the new ids, the whole old version goes to `data/history/` (readable for L3). The conflict rules run again at approval against everything in force: new conflicts stop it once (409 `CONFLICTS_ADDED`), even with an override. The full rules are in [AGENT_INDEX.md](./AGENT_INDEX.md), *Approval semantics*.

## Zero-touch connector (`data/inbox/`, `WATCHED_INBOX_DIR`)
`.pdf/.docx/.md/.txt`; dotfiles, symlinks, other extensions ignored; > 10 MB and unreadable/empty files are reported as failed; file names are NFC-normalised and keep umlauts. Per file: SHA-256 → skip when unchanged or a diff of the same name is pending → stage as *Auto-Connector (watched_inbox)* with `minRole L2`, or the higher role of the document it belongs to → one atomic DB write records the hash and appends `AUTO_CONNECTOR_SYNC`. Triggers: `sync_inbox` action / `POST /sync-inbox` and, with `AUTO_SYNC=1`, a 30 s thread. The CISO still approves everything.

## Audit trail and report
Hash-chained log (not append-only storage): `v: 2` entries hash a JSON array of the nine fields; legacy entries (no `v`) hash the `|`-joined fields; both verify. `meta.auditAnchor` (HMAC over entry count + head hash, written by Python and Node) makes deleting the newest entries or rewriting the chain **detectable by anyone holding the secret** — with the demo secret file next to the data that protection is weak, and in production the secret protects only if it stays out of reach of the person editing the data. Verified by running: field tamper → `brokenAt AUD-xxxx`, tail truncation → `ANCHOR`, content edit of a policy → recomputed `contentHash` ≠ stored `sha256`, interleaved Node/Python writes stay valid, legacy chains stay valid. Denials are sampled (≤ 1 entry per actor/action/minute, suppressed count in the next entry). The snapshot shows the last 200 entries (`auditTotal` for the rest; the chain is verified over all). `export_report` (L2+, itself audited) returns policies with recomputed content hashes, `policySetHash`, the full log, tickets and a `reportHash` over the canonical JSON of the whole body; CSV additionally lists tickets and neutralises formula-injection cells. Printable attestation: *Drucken / PDF*.

## Verification performed (QA pass on branch `qa-hardening`)
Everything below was executed against running servers, not just read (December 2026, while Node still had an import and approval path of its own): `tsc`, `next build`, `py_compile`; first start in demo and production; gateway action × token matrix (79 requests, no 5xx, correct 403s); L1/L2 leakage checks; dynamic proof (10 → 15 Zeichen) in Node-only and Python+Ollama mode; KI policy answerable after approval; watched-inbox scenarios in both engines (13 checks each); hostile PDF/DOCX uploads (empty, encrypted, 320 pages, corrupt, 400 MB zip bomb); 48 concurrent mixed Node/Python calls; stale/foreign lock handling; Python killed mid-request; browser flows incl. XSS payloads in questions, document titles/text, authors and tickets (nothing executed; payloads rendered as text); backend status label in all three states. Test scripts were kept outside the repo.

## Known limitations and RAG proposals
**Security / operations**
- Run Ollama with `OLLAMA_NUM_PARALLEL=1` (one request at a time): required for reproducible answers. Profiles: 30B (default, 30B + bge-m3 ≈ 18.7 GB, Mac Mini 32 GB) or 7B (`LLM_MODEL=qwen2.5:7b`, ≈ 5.5 GB, fewer answers). Requests queue in front of the model (`engine/model_queue.py`): a question waits at most `LLM_QUEUE_WAIT` (60 s), then it gets search hits marked as overloaded.
- Personal accounts for L2/L3 only, managed on the server; no SSO, no second factor. L1 is unauthenticated by design, so L1 ticket creation is capped/idempotent instead of authenticated.
- Audit log is tamper-evident, not tamper-proof or append-only; the anchor secret must be kept outside the data directory (production) — demo mode cannot give that guarantee. No external anchoring/signing service.
- Rate limits are per process and in memory; per-IP needs `TRUST_PROXY=1` behind a reverse proxy. Every transaction rewrites the whole JSON file and each snapshot verifies the whole chain (fine for MVP scale, not for tens of thousands of entries).
- CI runs build, type check and unit tests (`eval/tests/`), but no model: the eval harness (`eval/eval.py`) is run by hand.
- Node and Python differ in synonym/stop lists (Node only returns search hits). `NODE_ENV=production` set only for Node (e.g. `next start`) while Python runs in demo mode makes the secrets disagree — export the same variables for both.
**RAG quality today:** far fewer right answers on real documents than on the invented ones; see [FACT_SHEET.md](./FACT_SHEET.md) (German). The table below rests on invented documents.

**Engine v2 (frozen 2026-10-30; `qwen3:30b-a3b-instruct-2507-q4_K_M` / fallback `qwen2.5:7b`, `bge-m3`; Ollama with `OLLAMA_NUM_PARALLEL=1`):**
| Set | Profile | correct | false answers | notes |
|---|---|---|---|---|
| dev comp_1 (205 answerable, 39 unanswerable) | 30B | 147 | 0 | 39/39 refused, contradictions 16/19 (1 false flag), stage-2 p50/p95 4.3/7.0 s |
| dev comp_2 (30 answerable, 10 unanswerable) | 30B / 7B | 13 / 10 | 0 / 0 | 7B p95 10.3 s |
| holdout H50 (43 answerable) | 30B / 7B | 21 / 18 | 2 / 0 | deterministic over 2 passes |
| holdout ChemAlp (24 answerable, own corpus) | 30B / 7B | 10 / 7 | 1 / 1 | deterministic over 2 passes |
Without Ollama / local engine: search hits only, 0 false answers. v1 (heuristic judge, 768b09b) for comparison: dev 30B 133/205 · 9/30, 7B 86/205 · 6/30, holdout H50 30B 17/43 (1 false), 7B 14/43, ChemAlp 30B 6/24, 7B 4/24. Dev numbers are measured on the dev sets the rules were built on; the holdouts were run by the product owner (aggregates only). Determinism needs `OLLAMA_NUM_PARALLEL=1`: with parallel slots one dev question (1/40) gave different outputs for an identical prompt.

**Known residual limit — subject swap when the right passage is missing:** if retrieval does not bring the passage about the asked subject into the evidence pack, the model can quote a verbatim passage about a neighbouring subject (password change for a safe-key question, access recertification for a fire drill) and carry its statement over. Quote, number, negation, role and the subject check call cannot catch it when the passage looks on topic (the check caught 9/10 invented near swaps but none of the real holdout cases). Every answer shows the verbatim source sentence with document and section, so the reader can see which subject the source talks about.

Other known limits: who-questions need a recognised role noun; contradictions S-5, R-3, I-17 are not found and RD-2 is flagged against an unrelated deadline; about a fifth of the answerable dev questions end as search hits because the fact is in no retrieved window (retrieval miss); the stage-2 p95 is above 6 s on a MacBook.
