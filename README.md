# Pocket CISO

Pocket CISO is an on-premise compliance and policy assistant for DACH organizations. It combines a Next.js workspace with a local FastAPI/Ollama RAG engine to answer policy questions with citations, stage document changes for CISO approval, detect cross-document conflicts, and preserve an auditable governance trail.

The prototype is designed for a controlled enterprise demo:

- **Pipeline B — questions (“Fragen”):** stateless, RBAC-filtered retrieval with German and English query support, grounded answers, citations, telemetry, and a hard fallback when evidence is insufficient.
- **Pipeline A — approval (“Freigabe”):** PDF, DOCX, Markdown, and TXT ingestion; semantic red/green diffs; table-aware chunking; conflict detection; ticket-backed approval; and merge to the live policy collection.
- **Zero-touch ingestion:** the `data/inbox/` folder (gitignored; sample documents in `dummy-data/comp_1_policy-samples/docs/`) acts as a SharePoint/SMB connector stand-in. Manual sync or an optional polling cycle stages changed files for CISO review.
- **Closed-loop governance:** internal tasks and their resolution (nothing is sent to Jira or ServiceNow), hash-chained audit logs, JSON/CSV export, and a printable executive summary.
- **Readable without the engine:** if Python is down, reading, search hits, tickets and export go on; new documents and approvals wait until it is back.

> **Disclaimer:** Pocket CISO is an assistive prototype. It is not legal advice and does not provide legally binding approval. Answers are based only on indexed, approved policy content.

## Quick start

### 1. Install dependencies

```bash
npm install                                   # Node.js 20.9+
python3 -m venv engine/.venv                  # Python 3.12+
engine/.venv/bin/pip install -r engine/requirements.txt
```

For the full local AI path, install Ollama and download the configured models:

```bash
ollama pull qwen3:30b-a3b-instruct-2507-q4_K_M   # default answer model (≈ 18.7 GB with bge-m3)
ollama pull bge-m3
ollama pull qwen2.5:7b                          # optional fallback profile: LLM_MODEL=qwen2.5:7b
OLLAMA_NUM_PARALLEL=1 ollama serve             # one request at a time: required for reproducible answers
```

The UI and Python rule engine can still run when Ollama is unavailable.

Operating the system on its own machine (models and digests, Ollama settings, GPU memory limit, health check, backup, updates, known limits): [docs/OPERATIONS.md](./docs/OPERATIONS.md) (German).

### 2. Start the system in demo mode

Demo mode needs two terminals from the repository root and a folder **without `.env`**: `next dev` reads a `.env` by itself, the engine does not. The demo passwords then fail, and imports and approvals answer 403. With a `.env` from `npm run setup`, start as described under [Lokal starten](#lokal-starten).

**Terminal 1 — FastAPI engine**

```bash
POCKET_CISO_DEMO=1 npm run engine          # = engine/.venv/bin/python -m engine.api
```

**Terminal 2 — Next.js frontend**

```bash
POCKET_CISO_DEMO=1 npm run dev
```

Open <http://localhost:3000>. The Python API listens on <http://127.0.0.1:8000>.

Demo credentials:

- **L1 Employee:** `employee@company.at` — no password
- **L2 IT-Admin:** `admin@company.at` / `admin2026`
- **L3 CISO:** `ciso@company.at` / `ciso2026`

These credentials are available only when an explicit demo flag is set. `POCKET_CISO_DEMO_MODE=1` is accepted as a compatibility alias.

### 3. Optional watched-inbox polling

The UI’s **Eingangsordner lesen** action is always available. To also poll the inbox every 30 seconds:

```bash
POCKET_CISO_DEMO=1 AUTO_SYNC=1 npm run engine
```

Place `.pdf`, `.docx`, `.md`, or `.txt` files in `data/inbox/` (or set `WATCHED_INBOX_DIR`); for the demo copy the samples with `mkdir -p data/inbox && cp dummy-data/comp_1_policy-samples/docs/* data/inbox/`. Files are SHA-256 deduplicated and staged with L2 connector clearance; the CISO must still approve them.

## Lokal starten

Einmalig: Abhängigkeiten installieren und die Konfiguration anlegen.

```bash
npm run setup               # Pakete, Build und eine .env mit zufälligen Geheimnissen
```

```bash
npm run serve               # Engine und Oberfläche zusammen, http://localhost:3000, Strg-C beendet beide
```

Zum Entwickeln stattdessen zwei Terminals im Repository-Root; in **beiden** zuerst die Env laden (beide Prozesse brauchen dieselben Werte):

```bash
set -a; source .env; set +a
npm run engine              # Terminal 1: Python-Engine auf http://127.0.0.1:8000
npm run dev                 # Terminal 2: UI auf http://localhost:3000
```

Login: L1 ohne Passwort; L2 mit dem Wert von `POCKET_CISO_L2_PASSWORD`, L3 mit dem Wert von `POCKET_CISO_L3_PASSWORD` aus der `.env`. Persönliche Konten statt gemeinsamer Passwörter: [Betriebsanleitung, Abschnitt 6](./docs/OPERATIONS.md#6-start).
Ohne Demo-Flag startet die Datenbank leer; Richtlinien kommen über Upload oder `data/inbox/` (Beispiele: `cp dummy-data/comp_1_policy-samples/docs/* data/inbox/`, dann *Eingangsordner lesen*).

## Production configuration

Never run a deployment with the seeded demo credentials. Stop the system before an update:

```bash
npm run setup       # once, and after every update: packages, build, and a .env with random secrets if there is none
npm run serve       # both processes in production mode; Ctrl-C stops both
```

Then create a personal account for the CISO: `npm run accounts -- add ciso@firma.at L3` ([the first day](./docs/OPERATIONS.md#6-start)).

`npm run serve` names a port that is in use, a missing model or an unreachable model server. If one process ends, the other is stopped too. Autostart: [operations manual, section 6](./docs/OPERATIONS.md#autostart-macos).

In production mode:

- demo flags are ignored; L2/L3 passwords (≥ 14 characters) and the secret (≥ 32 characters) are mandatory;
- a missing database starts **empty** with the role accounts and one genuine `DB_INITIALIZED` audit event — no demo policies, diffs or backdated history;
- passwords are checked with scrypt and are never stored in `data/`; the HMAC secret is never written to disk;
- `reset_demo` is disabled (403);
- missing configuration returns a generic 503 `AUTH_CONFIG_MISSING` (details only in the server log);
- put a reverse proxy with TLS in front and set `TRUST_PROXY=1` so rate limits work per client IP. **The proxy must overwrite (not append to) `X-Forwarded-For`** — otherwise a client can forge it and bypass the limits. Without `TRUST_PROXY=1` all users share one rate-limit bucket (widened ×10).

In demo mode (`POCKET_CISO_DEMO=1`) a local `data/.auth-secret` is generated with owner-only permissions when no `POCKET_CISO_SECRET` is supplied. Keep data directories out of backups that are readable by untrusted users: they contain the audit log and policy content.

## Main workflows

### Ask a policy question

1. Ask a question in **Fragen**. Without a login you ask as an employee (L1); **Anmelden** at the top right signs you in as IT administration (L2) or CISO (L3).
2. Read the answer on the left (the original sentences of the document, in its language, never a phrasing by the model) and the passage of the original on the right, with the key sentence marked. Numbers in the answer switch between its sources; **Ganzes Dokument** opens the whole document.
3. Review the question parts, RBAC filter, retrieval score, lexical support, verification (span verifier, or "Nicht geprüft, keine Antwort" for search hits), chunk hash, engine mode, and latency under **Details zur Prüfung** (L2 and L3). The retrieval score is a raw similarity, not a probability.
4. Results are one of three kinds: a verified **answer**, labelled **search hits** (sources found but not confirmed as an answer, including "Mögliche Widersprüche" between documents), or a **fallback** ("Keine belegbare Antwort im freigegebenen Bestand.") with a CISO-office ticket.

### Stage and approve a policy update

1. Open **Freigabe**.
2. Click **Dokument einreichen** to upload a PDF/DOCX/Markdown/TXT file or paste policy text.
3. Choose who may read it and an optional replacement document. If a similar document is in force, the CISO decides before the approval whether the draft replaces it.
4. Go through the document from top to bottom: what it replaces, what changes (old and new side by side), conflicts with other documents, who may read it. The bar at the bottom always says what is still open.
5. Create a task per conflict (**Aufgabe anlegen**) and resolve it under **Bestand**, **Aufgaben**, or choose **Trotzdem freigeben** and give a reason (≥ 10 characters; audited with the conflict ids).
6. Approve and merge: changed clauses replace their predecessors, clauses that no longer exist are removed, and the replaced version stays readable for the CISO (**Frühere Fassungen** in the document). A stale base (live data changed since staging) is rejected.

### Sync the watched inbox

Use **Eingangsordner lesen** beside the staging button, or enable `AUTO_SYNC=1`. The connector:

- scans supported files without following symlinks or dotfiles;
- compares file SHA-256 values with `meta.ingestedFiles`;
- skips unchanged files and already-pending diffs;
- preserves table rows as self-contained semantic statements;
- records staging, hashes, and `AUTO_CONNECTOR_SYNC` audit entries atomically.

### Resolve tickets and export evidence

In **Bestand** (tabs **Dokumente**, **Antworten**, **Aufgaben**, **Protokoll**):

- as CISO, open a document to confirm it at its yearly review, withdraw it, and read earlier versions;
- resolve tickets as an L2/L3 user with a resolution note;
- as L3, answer an open question once with its source (**Frage beantworten**): everybody with the reading role who asks exactly that question gets it at once, until a source document changes;
- export the NIS-2 audit report as JSON or CSV;
- open **Audit-Bericht drucken oder als PDF** to print the governance summary.

The report includes active policies with recomputed content hashes, the hash-chain status, recent approvals, a policy-set hash, and a report hash over the whole report (policies, audit log, tickets). The audit log is hash-chained and anchored with an HMAC, which makes tampering detectable — it is not append-only storage and not a legal certification.

External signing or anchoring is still required when the audit store itself must be treated as independently tamper-evident.

## Architecture

```text
Browser
  │
  ▼
Next.js /api/v1 gateway
  ├── Python FastAPI :8000 ── Ollama :11434
  │     └── BM25 + BGE-M3 (RRF), Qwen3 30B (fallback Qwen2.5 7B): one structured answer call + code guarantees, document parsing
  └── in the gateway itself
        └── login, tickets, reject, withdraw, export; keyword search hits while Python is down

Shared data
  ├── data/pocket-ciso-db.json
  ├── data/.db.lock
  ├── data/history/ (replaced and withdrawn versions)
  └── Python: data/vectors.json, data/injection-cache.json
```

The gateway routes queries, imports and approvals to Python (without Ollama, Python returns search hits only). Queries fall back to the local engine (search hits only) when Python is unavailable; importing and approving documents then answers 503 `ENGINE_OFFLINE`: there is no second write path. Authentication, ticket resolution, audit export, and demo reset remain local gateway actions.

## Backend endpoints

The FastAPI service exposes:

| Endpoint | Purpose |
|---|---|
| `GET /health` | Backend, Ollama, model, vector, and database status |
| `POST /query-fast` | Stage 1 of a two-stage answer: verbatim search hits with a highlighted key sentence, no LLM |
| `POST /query` | Stateless RBAC-filtered RAG query with citations and telemetry (stage 2) |
| `POST /stage-file` | Upload or stage policy text for semantic diff and conflict scanning |
| `POST /sync-inbox` | Scan and stage changed watched-inbox documents |
| `POST /approve/{diff_id}` | Approve a staged diff and merge it into the live collection |
| `POST /decide-replacement/{diff_id}` | The CISO says whether a draft replaces a similar document or stands on its own |

The Next.js gateway also exposes local actions for authentication, tickets, rejection, audit export, snapshots, and demo reset.

## Repository layout

```text
README.md
docs/                 AGENT_INDEX.md (lookup table), ARCHITECTURE_OVERVIEW.md; in German: OPERATIONS.md (operation), FACT_SHEET.md (measurements),
                      METHODIK.md (how it is measured), KOMPONENTEN.md (packages, licences), UI_NOTES.md, DEMO.md, OWNER_RUNS.md
engine/               Python engine: api.py (FastAPI), config, llm, model_queue, store, staging, inbox, history, accounts, backup,
                      ingest/ (parse, clean, chunk; in a process of its own), search/ (normalize, facts, lexical, dense),
                      answer/ (gate, evidence, structured, verify, compose, contradictions, keysentence, pipeline), glossary.json
eval/                 eval.py (harness, --company), tests/, prereg/ (pass rules written before a measurement)
dummy-data/           fictitious companies: <comp>/docs/, questions.jsonl, overview.md, optional doc_roles.json, dev_only.txt, forbidden_markers.txt
src/                  Next.js: app/ (UI + /api/v1 gateway), components/, lib/ (db/ = gateway's data access)
scripts/              setup, serve, .env for the commands, component list
data/                 runtime state incl. data/inbox/; gitignored
```

See [docs/AGENT_INDEX.md](./docs/AGENT_INDEX.md) for the file-to-symbol lookup and [docs/ARCHITECTURE_OVERVIEW.md](./docs/ARCHITECTURE_OVERVIEW.md) for the detailed pipeline and governance model.

## Verification

Run the mandated static checks:

```bash
rm -f tsconfig.tsbuildinfo && npx tsc --noEmit && npm run build
engine/.venv/bin/python -m compileall -q engine eval
npm run test:engine                      # no Ollama needed; also needs: engine/.venv/bin/pip install -r engine/requirements-dev.txt
engine/.venv/bin/python eval/eval.py --label X [--company comp_2] --modes ollama,noollama,node   # dev eval → /tmp/pocket-ciso-rag/results/X
```

Model switch only via `LLM_MODEL` (default `qwen3:30b-a3b-instruct-2507-q4_K_M`, 18.7 GB with bge-m3; fallback profile `LLM_MODEL=qwen2.5:7b`, 5.5 GB); `LLM_NUM_CTX` (4096) and `LLM_KEEP_ALIVE` (30m) tune Ollama. Run Ollama with `OLLAMA_NUM_PARALLEL=1`. CI runs the same checks on every pull request. Measured numbers are in `docs/FACT_SHEET.md`. Behavioural checks (RBAC matrix, dynamic proof, inbox scenarios, hostile uploads, concurrency) were run against live servers during the QA pass; see *Verification performed* in `ARCHITECTURE_OVERVIEW.md`.

## Current limitations and roadmap

This is a local MVP, not a production certification platform. See [docs/ARCHITECTURE_OVERVIEW.md](./docs/ARCHITECTURE_OVERVIEW.md) → *Known limitations and RAG proposals*, and the [fact sheet](./docs/FACT_SHEET.md) (German) for measured numbers. In short:

- personal accounts for L2/L3 are managed on the server (`npm run accounts`); no OIDC/Entra ID SSO, no second factor, L1 has no login;
- tamper-evident (hash chain + HMAC anchor), not append-only: PostgreSQL / an external anchor or signing service is needed for stronger guarantees;
- in-memory, per-process rate limits (per-IP needs a reverse proxy with `TRUST_PROXY=1`);
- answer quality: **on real, unseen documents the system answers far fewer questions correctly than on the bundled sample documents**; the others end mostly as search hits or abstentions, not as answers; the code guarantees (verbatim quote, numbers/units, negation, modality, roles, subject check) cannot catch a **subject swap when the passage about the asked subject was not retrieved** — the model then quotes a neighbouring subject verbatim (holdouts H50 + ChemAlp: 30B 3 false answers, 7B 1); every answer shows its source sentence, document and section;
- OCR for scanned PDFs, multi-tenant collections, real Jira/ServiceNow connectors.
