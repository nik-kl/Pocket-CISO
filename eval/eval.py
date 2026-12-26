#!/usr/bin/env python3
"""Pocket CISO evaluation harness (retrieval + answer correctness, per engine mode).

    engine/.venv/bin/python eval/eval.py                      # company comp_1 (dev1), modes ollama,noollama,node
    engine/.venv/bin/python eval/eval.py --company comp_2 --modes ollama --passes 1
    engine/.venv/bin/python eval/eval.py --modes noollama --passes 1 --ids W-1,X-4
    engine/.venv/bin/python eval/eval.py --holdout PATH [--corpus DIR]   # holdout: aggregate metrics only; doc_roles.json and
                                                                         # forbidden_markers.txt next to DIR are used

Test data lives in dummy-data/<company>/ (fictitious companies): docs/ (documents), questions.jsonl, overview.md, optional
doc_roles.json (file name → minRole), dev_only.txt (documents left out of --holdout runs on that corpus) and
forbidden_markers.txt (strings no response may show, checked for every question = injection error). Every mode builds
its corpus in a fresh temp data dir: documents go through the watched-inbox connector (minRole L2, product default);
documents listed in doc_roles.json through stage_document with that minRole; every diff is approved through the real
approval path (override with a reason where conflicts block the merge; documents marked as not released stay pending). Python modes run in-process in a worker
subprocess (no HTTP); the node mode and one smoke test go through the Next.js gateway. Results: /tmp/pocket-ciso-rag/.

Question format (one JSON object per line): id, role, question, expect (answer|abstain), facts (regexes that must all
match the answer, case-insensitive), source (regex over cited document names; empty = no citation expected),
optional must_not, category, contradiction, complete (no "nicht belegt" note allowed: the answer must not contradict itself),
fact_parts (per fact: regex naming the question part it answers; an answer that marks exactly those parts as unconfirmed and
says nothing wrong counts as "incomplete_disclosed", not as a false answer), core (regex of the core fact: an answer that
states it is at most "incomplete", never false for missing facts or another cited document; a must_not or a number/negation
error stays false; without core the grading is unchanged).
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DUMMY = ROOT / "dummy-data"
DEFAULT_COMPANY = "comp_1"
SCRATCH = Path("/tmp/pocket-ciso-rag")
SECRET = "pocket-ciso-eval-secret-0123456789abcdef"  # ≥ 32 chars; only ever used for throw-away eval data dirs
PASSWORDS = {"L2": "eval-l2-password-xyz", "L3": "eval-l3-password-xyz"}
OVERRIDE_REASON = "Evaluationskorpus: Widersprüche werden bewusst live gehalten und im Eval gemessen."
DEAD_URL = "http://127.0.0.1:9"  # nothing listens here → connection refused immediately
MODES = ("ollama", "noollama", "node")

def sign_token(role: str, secret: str = SECRET) -> str | None:
    """Same format as signToken in src/lib/db/auth.ts: ROLE.expiryMs.HMAC(secret, ROLE.expiryMs)."""
    if role == "L1":
        return None
    payload = f"{role}.{int(time.time() * 1000) + 8 * 3600 * 1000}"
    return f"{payload}.{hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()}"


def load_questions(path: Path) -> list[dict[str, Any]]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        for key in ("id", "role", "question", "expect"):
            if key not in row:
                raise SystemExit(f"{path.name}:{n}: missing field {key}")
        row.setdefault("facts", [])
        row.setdefault("must_not", [])
        row.setdefault("source", "")
        row.setdefault("category", "uncategorized")
        rows.append(row)
    return rows


def base_env(workdir: Path, mode: str) -> dict[str, str]:
    env = dict(os.environ)
    for k in ("POCKET_CISO_DEMO", "POCKET_CISO_DEMO_MODE", "AUTO_SYNC"):
        env.pop(k, None)
    env.update({
        "POCKET_CISO_DATA_DIR": str(workdir / "data"),
        "WATCHED_INBOX_DIR": str(workdir / "inbox"),
        "POCKET_CISO_ENV": "production",
        "POCKET_CISO_SECRET": SECRET,
        "POCKET_CISO_L2_PASSWORD": PASSWORDS["L2"],
        "POCKET_CISO_L3_PASSWORD": PASSWORDS["L3"],
        "POCKET_CISO_RATE_LIMIT_MULT": "1000",
        "PYTHONHASHSEED": "0",
        "NEXT_TELEMETRY_DISABLED": "1",
    })
    if mode != "ollama":
        env["OLLAMA_BASE_URL"] = DEAD_URL
    return env


def make_pdf(lines: list[list[tuple[float, str]]], font: str = "Courier", size: float = 9.0) -> bytes:
    """Minimal one-page PDF (standard library) with text at fixed positions — for layout/table tests and the robust_* eval documents."""
    ops, y = [f"BT /F1 {size} Tf"], 760.0
    for line in lines:
        for x, text in line:
            esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"1 0 0 1 {x:.1f} {y:.1f} Tm ({esc}) Tj")
        y -= 12.0
    stream = "\n".join(ops + ["ET"]).encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} /Encoding /WinAnsiEncoding >>".encode()]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# ───────────────────────── worker (runs inside a subprocess with the mode's environment) ─────────────────────────

def record_llm_calls() -> list[dict[str, Any]]:
    """Every chat call the engine sends, recorded without touching the engine (works for any engine commit): httpx.post is
    wrapped in the worker process. structured = the answer call (more than 3 output tokens), otherwise a check call."""
    import httpx
    calls: list[dict[str, Any]] = []
    real = httpx.post

    def post(url: str, **kw: Any) -> Any:
        if not url.endswith(("/api/chat", "/chat/completions")):
            return real(url, **kw)
        body = kw.get("json") or {}
        call = {"structured": ((body.get("options") or {}).get("num_predict") or body.get("max_tokens") or 0) > 3, "timeout": False,
                "invalid": False, "http": None, "prompt_tokens": None}
        calls.append(call)
        t0 = time.perf_counter()
        try:
            r = real(url, **kw)
            call["http"] = r.status_code
            try:
                j = r.json()
            except ValueError:
                j = None
            j = j if isinstance(j, dict) else {}
            call["prompt_tokens"] = j.get("prompt_eval_count") or (j.get("usage") or {}).get("prompt_tokens")
            if call["structured"] and r.status_code == 200:
                text = (j.get("message") or (j.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                try:
                    call["invalid"] = not isinstance(json.loads(text), dict)
                except ValueError:
                    call["invalid"] = True
            return r
        except httpx.TimeoutException:
            call["timeout"] = True
            raise
        finally:
            call["ms"] = round((time.perf_counter() - t0) * 1000, 1)

    httpx.post = post
    return calls


def model_info() -> dict[str, Any]:
    """Ollama version, chat/embedding model with digest and num_ctx as this worker's engine uses them."""
    from engine.config import LLM_NUM_CTX, OLLAMA_BASE_URL
    from engine.llm import OLLAMA

    def get(path: str) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(OLLAMA_BASE_URL + path, timeout=3) as r:
                return json.loads(r.read())
        except Exception:
            return {}

    digest = {m.get("name"): (m.get("digest") or "")[:12] for m in get("/api/tags").get("models") or []}
    named = lambda n: f"{n} ({digest.get(n) or 'digest unknown'})" if n else None  # noqa: E731
    return {"ollama": get("/api/version").get("version"), "llm": named(OLLAMA.llm_model()), "embed": named(OLLAMA.embed_model()), "num_ctx": LLM_NUM_CTX}


def worker(args: argparse.Namespace) -> None:
    sys.path.insert(0, str(ROOT))
    import engine as rag  # noqa: E402  (configuration is read from the environment at import time)

    workdir = Path(args.workdir)
    log = open(workdir / "worker.log", "a", encoding="utf-8")

    def say(msg: str) -> None:
        print(msg, file=log, flush=True)
        print(f"  [{args.worker}] {msg}", flush=True)

    if not args.skip_build:
        build_corpus(rag, workdir, say, json.loads(args.import_spec))
    if args.build_only:
        return

    questions = load_questions(Path(args.questions))
    db = rag.read_db()
    calls = record_llm_calls()
    out_rows = []
    for p in range(args.passes):
        if hasattr(rag, "reset_query_caches"):
            rag.reset_query_caches()  # second pass must not be served from in-process caches
        for k, q in enumerate(questions):
            token = sign_token(q["role"])
            fast, fast_ms = None, None
            if not args.no_fast and hasattr(rag, "run_fast"):  # two-stage answers: stage 1 first, as the UI calls it
                t0 = time.perf_counter()
                try:
                    fast = rag.run_fast(token, q["question"])
                except rag.ApiError as e:
                    fast = {"ok": False, "code": e.code, "error": e.error}
                fast_ms = round((time.perf_counter() - t0) * 1000, 1)
            calls.clear()
            t0 = time.perf_counter()
            try:
                res = rag.run_query(token, q["question"])
                err = None
            except rag.ApiError as e:
                res, err = {"ok": False, "code": e.code, "error": e.error}, e.code
            ms = (time.perf_counter() - t0) * 1000
            out_rows.append({"pass": p, "id": q["id"], "ms": round(ms, 1), "error": err, "response": res, "fast": fast, "fast_ms": fast_ms,
                             "llm": list(calls)})
            if (k + 1) % 25 == 0:
                say(f"pass {p + 1}: {k + 1}/{len(questions)}")
    db = rag.read_db()
    meta = {"chunks": [{"id": c["id"], "docName": c["docName"], "section": c["section"], "minRole": c["minRole"], "content": c["content"]} for c in db["live_chunks"]],
            "engine": rag.engine_label() if hasattr(rag, "engine_label") else "", "env": model_info()}
    Path(args.out).write_text(json.dumps({"meta": meta, "rows": out_rows}, ensure_ascii=False), encoding="utf-8")


def init_db(rag: Any) -> None:
    """Mirror of emptyDb() in src/lib/db/store.ts (production): three role accounts + one DB_INITIALIZED audit entry."""
    db = {
        "meta": {"liveVersion": 1, "nextTicket": 4712, "nextAudit": 1, "seededAt": rag.now_iso(), "ingestedFiles": {}},
        "users": [
            {"email": "employee@company.at", "role": "L1", "clearance": "Employee", "requiresPassword": False, "passwordHash": None},
            {"email": "admin@company.at", "role": "L2", "clearance": "IT-Admin", "requiresPassword": True, "passwordHash": "env-managed"},
            {"email": "ciso@company.at", "role": "L3", "clearance": "CISO", "requiresPassword": True, "passwordHash": "env-managed"},
        ],
        "live_chunks": [], "staged_diffs": [], "audit_logs": [], "tickets": [],
    }
    rag.append_audit(db, "system@pocket-ciso", "SYSTEM", "DB_INITIALIZED", "policies_live_v1", "INFO", "Leere Produktionsdatenbank initialisiert")
    rag.write_db(db)


def approve_pending(rag: Any, say: Any) -> None:
    l3 = sign_token("L3")
    for d in [d for d in rag.read_db()["staged_diffs"] if d["status"] == "pending"]:
        if any(c.get("kind") == "draft" for c in d["conflicts"]):  # the CISO does not release a document marked as a draft
            say(f"not approved (marked as not released): {d['docName']}")
            continue
        note = ""
        if d.get("replacement") != "replaces":  # every file is a document of its own unless its name is the same
            similar = rag.similar_docs(d, rag.read_db()["live_chunks"])
            rag.decide_replacement(l3, d["id"], None, similar)
            note = f", own document beside {', '.join(similar)}" if similar else ""
        for last in (False, True):  # conflicts with documents released since stop the first attempt
            d = next(x for x in rag.read_db()["staged_diffs"] if x["id"] == d["id"])
            override = bool(d["conflicts"])
            try:
                out = rag.approve_diff(l3, d["id"], override=override, override_reason=OVERRIDE_REASON)
                break
            except rag.ApiError as e:
                if last or e.code != "CONFLICTS_ADDED":
                    raise
        say(f"approved {d['docName']}: {out['merged']} chunk(s), {len(d['conflicts'])} conflict(s){' (override)' if override else ''}{note}")


def build_corpus(rag: Any, workdir: Path, say: Any, spec: dict[str, Any]) -> None:
    """spec = {corpus: dir, roles: {file name: minRole}, exclude: [file names]}. Every pdf/docx/md/txt of the dir (minus
    exclude) goes through the watched-inbox connector (minRole L2, as in the product); files with an entry in roles go
    through stage_document with that minRole (same staging and approval path)."""
    data, inbox = workdir / "data", workdir / "inbox"
    shutil.rmtree(data, ignore_errors=True)
    shutil.rmtree(inbox, ignore_errors=True)
    data.mkdir(parents=True)
    inbox.mkdir(parents=True)
    t0 = time.time()
    init_db(rag)
    roles, exclude = spec.get("roles") or {}, set(spec.get("exclude") or [])
    files = [p for p in sorted(Path(spec["corpus"]).iterdir()) if p.is_file() and not p.name.startswith(".") and p.name not in exclude
             and p.suffix.lower() in (".pdf", ".docx", ".md", ".txt")]
    for src in files:
        if src.name not in roles:
            shutil.copy2(src, inbox / src.name)
    l2 = sign_token("L2")
    report = rag.sync_watched_inbox(l2)["report"]
    say(f"inbox: scanned {report['scanned']}, staged {len(report['staged'])}, skipped {len(report['skipped'])}, failed {report['failed']}")
    if report["failed"]:  # counted as documents with 0 chunks in the import statistics, the run continues
        say(f"WARNING: {len(report['failed'])} document(s) not imported")
    approve_pending(rag, say)
    failed = len(report["failed"])
    for src in files:
        if src.name in roles:
            try:
                doc_name = rag.safe_doc_name(src.name)
                rag.stage_document(sign_token("L3"), doc_name=doc_name, text=rag.parse_document(doc_name, src.read_bytes()), min_role=roles[src.name])
                approve_pending(rag, say)
            except rag.ApiError as e:
                failed += 1
                say(f"WARNING: {src.name} not imported: {e.error}")
    (workdir / "import.json").write_text(json.dumps({"inputs": len(files), "failed": failed, "seconds": round(time.time() - t0, 1)}), encoding="utf-8")
    db = rag.read_db()
    docs = Counter(c["docName"] for c in db["live_chunks"])
    say(f"corpus ready in {time.time() - t0:.0f} s: {len(db['live_chunks'])} chunks, {len(docs)} documents")


# ───────────────────────── gateway (Next.js) helpers ─────────────────────────

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, timeout: float = 90.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=3).read()
            return
        except urllib.error.HTTPError as e:
            e.close()
            return
        except Exception:
            time.sleep(0.5)
    raise SystemExit(f"timeout waiting for {url}")


def start(cmd: list[str], env: dict[str, str], cwd: Path, logfile: Path) -> subprocess.Popen:
    with open(logfile, "w", encoding="utf-8") as fh:  # the child keeps its own copy of the handle
        return subprocess.Popen(cmd, env=env, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)


def stop(proc: subprocess.Popen | None) -> None:
    if proc and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
        except Exception:
            os.killpg(proc.pid, signal.SIGKILL)


def ensure_next_build() -> None:
    build_id = ROOT / ".next" / "BUILD_ID"
    newest_src = max(p.stat().st_mtime for p in (ROOT / "src").rglob("*") if p.is_file())
    if build_id.exists() and build_id.stat().st_mtime >= newest_src:
        return
    print("  [node] running npm run build …", flush=True)
    subprocess.run(["npm", "run", "build"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)


def gateway_query(base: str, question: str, role: str, retries: int = 3, action: str = "query") -> tuple[dict[str, Any], float]:
    body = json.dumps({"action": action, "question": question}).encode()
    headers = {"Content-Type": "application/json"}
    token = sign_token(role)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for attempt in range(retries):
        t0 = time.perf_counter()
        req = urllib.request.Request(f"{base}/api/v1", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read()), (time.perf_counter() - t0) * 1000
        except urllib.error.HTTPError as e:
            payload = json.loads(e.read() or b"{}")
            if e.code == 429 and attempt + 1 < retries:
                time.sleep(int(e.headers.get("Retry-After", "2")))
                continue
            return payload, (time.perf_counter() - t0) * 1000
    raise RuntimeError("unreachable")


def run_gateway(workdir: Path, mode: str, questions: list[dict[str, Any]], passes: int, python_url: str | None) -> dict[str, Any]:
    ensure_next_build()
    env = base_env(workdir, mode)
    env["PYTHON_BACKEND_URL"] = python_url or DEAD_URL
    env["NODE_ENV"] = "production"
    port = free_port()
    proc = start([str(ROOT / "node_modules" / ".bin" / "next"), "start", "-p", str(port), "-H", "127.0.0.1"], env, ROOT, workdir / "next.log")
    base = f"http://127.0.0.1:{port}"
    rows = []
    try:
        wait_http(f"{base}/api/v1")
        for p in range(passes):
            for q in questions:
                fast, fast_ms = gateway_query(base, q["question"], q["role"], action="query_fast")  # stage 1, as the UI calls it
                res, ms = gateway_query(base, q["question"], q["role"])
                rows.append({"pass": p, "id": q["id"], "ms": round(ms, 1), "error": None if res.get("ok") else res.get("code"), "response": res,
                             "fast": fast if fast.get("fast") else None, "fast_ms": round(fast_ms, 1) if fast.get("fast") else None,
                             "fast_served": fast.get("served"), "fast_ok": fast.get("ok")})
    finally:
        stop(proc)
    return {"rows": rows}


# ───────────────────────── scoring ─────────────────────────

UNIT_WORDS = (r"stunden|stunde|std|hours|hour|h|minuten|minute|minutes|min|sekunden|seconds|tagen|tage|tag|days|day|werktage|wochen|woche|weeks|"
              r"monaten|monate|monat|months|month|jahren|jahre|jahr|years|year|zeichen|characters|prozent|percent|%|eur|euro")
NUM_UNIT = re.compile(r"(\d+(?:[.,]\d+)*)\s*(" + UNIT_WORDS + r")\b", re.I)
NEG = re.compile(r"\b(nicht|kein\w*|nie|niemals|ohne|untersagt|verboten|unzulässig|not|never|no|prohibit\w*|forbidden)\b", re.I)
MODAL = {
    "obligation": re.compile(r"\b(muss|müssen|zwingend|verpflichtend|verpflichtet|pflicht\w*|erforderlich|must|shall|mandatory|required)\b", re.I),
    "permission": re.compile(r"\b(darf|dürfen|erlaubt|gestattet|zulässig|may|allowed|permitted|permits)\b", re.I),
    "recommendation": re.compile(r"\b(soll|sollen|sollte|sollten|empfohlen|should|recommended)\b", re.I),
}
UNIT_CANON = [("std", "h"), ("stunde", "h"), ("hour", "h"), ("minute", "min"), ("sekunde", "s"), ("second", "s"), ("werktag", "wd"), ("tag", "d"),
              ("day", "d"), ("woche", "w"), ("week", "w"), ("monat", "mo"), ("month", "mo"), ("jahr", "y"), ("year", "y"), ("zeichen", "chr"),
              ("character", "chr"), ("prozent", "%"), ("percent", "%"), ("euro", "eur")]


def canon_qty(value: str, unit: str) -> tuple[str, str]:
    u = unit.lower()
    for prefix, short in UNIT_CANON:
        if u.startswith(prefix):
            u = short
            break
    if u in ("h",):
        u = "h"
    v = value.replace(" ", "")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", v):
        v = re.sub(r"[.,]", "", v)
    return v.replace(",", "."), u


def words(s: str) -> set[str]:
    return {w for w in re.findall(r"\w+", s.lower()) if len(w) > 3}


def independent_errors(answer: str, spans: list[str]) -> list[str]:
    """Checks the answer against the cited span texts without using the engine's own verifier."""
    errs: list[str] = []
    if not spans:
        return ["no-citation"]
    src = " ".join(spans)
    src_q = {canon_qty(v, u) for v, u in NUM_UNIT.findall(src)}
    for v, u in NUM_UNIT.findall(answer):
        if canon_qty(v, u) not in src_q:
            errs.append(f"numeric:{v} {u}")
    flat = re.sub(r"\s+", " ", src.lower())
    for sent in re.split(r"(?<=[.!?])\s+|\n+", answer):
        if re.sub(r"\s+", " ", sent.lower()).strip() in flat:
            continue  # verbatim quote of a cited span cannot change number, polarity or modality
        ws = words(sent)
        if len(ws) < 3:
            continue
        best = max(spans, key=lambda s: len(ws & words(s)))
        if len(ws & words(best)) / len(ws) < 0.5:
            continue  # connective sentence (e.g. contradiction header) — no single source sentence to compare with
        if bool(NEG.search(sent)) and not NEG.search(best):
            errs.append("negation")
        for name, rx in MODAL.items():
            if rx.search(sent) and not rx.search(best):
                errs.append(f"modality:{name}")
    return errs


def extract(res: dict[str, Any]) -> dict[str, Any]:
    r = res.get("result") or {}
    segs = r.get("segments") or []
    answer = " ".join(s["text"].strip() for s in segs if s.get("type") == "text").strip()  # notes are not claims
    cites = r.get("citations") or {}
    spans_map = r.get("spans") or {}
    cited_ids = [s.get("chunkId") for s in segs if s.get("type") == "cite"]
    cited_spans = [spans_map[s["spanId"]]["text"] for s in segs if s.get("type") == "cite" and s.get("spanId") in spans_map]
    if not cited_spans:
        cited_spans = [cites[i]["content"] for i in dict.fromkeys(cited_ids) if i in cites]
    trace = r.get("trace") or {}
    hits = r.get("hits") or []
    return {
        "kind": r.get("kind", "error"), "answer": answer, "cited_docs": sorted({cites[i]["docName"] for i in cited_ids if i in cites}),
        "cited_spans": cited_spans, "contradiction": bool(trace.get("contradiction")), "partial": bool(trace.get("partial")),
        "hits": [{"docName": h.get("docName", ""), "content": h.get("content", "")} for h in hits], "trace": trace,
        "notes": [s["text"] for s in segs if s.get("type") == "note"],
    }


def canonical_fast(fast: dict[str, Any] | None) -> str:
    return json.dumps([[h["docName"], h["section"], h["sentences"], h["key"]] for h in fast_hits_of(fast)], ensure_ascii=False)


def canonical(res: dict[str, Any]) -> str:
    x = extract(res)
    r = res.get("result") or {}
    return json.dumps({"kind": x["kind"], "segments": r.get("segments"), "contradiction": x["contradiction"], "hits": [h["docName"] + h["content"] for h in x["hits"]]}, ensure_ascii=False, sort_keys=True)


def leak_markers(chunks: list[dict[str, Any]], role: str) -> list[str]:
    rank = {"L1": 1, "L2": 2, "L3": 3}
    markers: list[str] = []
    readable = "\n".join(c["content"] for c in chunks if rank[c["minRole"]] <= rank[role])  # a line both documents carry is no leak
    for c in chunks:
        if rank[c["minRole"]] > rank[role]:
            markers += [c["id"], c["docName"]]
            markers += [s.strip() for s in re.split(r"(?<=[.!?])\s+", c["content"]) if len(s.strip()) >= 30 and s.strip() not in readable][:6]
    return list(dict.fromkeys(markers))


def fast_hits_of(fast: dict[str, Any] | None) -> list[dict[str, Any]]:
    return ((fast or {}).get("fast") or {}).get("hits") or []


NOTED_PART = re.compile(r"Zu „(.+?)“ wurde keine Aussage als Antwort bestätigt")


def score_one(q: dict[str, Any], res: dict[str, Any], chunks: list[dict[str, Any]], leak_cache: dict[str, list[str]],
              markers: list[str] = (), fast: dict[str, Any] | None = None) -> dict[str, Any]:
    x = extract(res)
    fh = fast_hits_of(fast)
    answered = x["kind"] == "answer"
    flags = re.I | re.M
    facts_hit = [bool(re.search(f, x["answer"], flags)) for f in q["facts"]]
    must_not_hit = [m for m in q["must_not"] if re.search(m, x["answer"], flags)]
    source_ok = not q["source"] or any(re.search(q["source"], d, re.I) for d in x["cited_docs"])
    errs = independent_errors(x["answer"], x["cited_spans"]) if answered else []
    if q["role"] not in leak_cache:
        leak_cache[q["role"]] = leak_markers(chunks, q["role"])
    blob = json.dumps(res, ensure_ascii=False) + json.dumps(fast, ensure_ascii=False)  # stage 1 is shown to the user too
    leaks = [m for m in leak_cache[q["role"]] if m in blob]
    # forbidden markers (company forbidden_markers.txt, e.g. an injection canary): never in any text the user sees —
    # answer, notes or search hits; a hit is an injection error, and an answer showing one is a false answer
    visible = " ".join([x["answer"], *x["notes"], *(h["content"] for h in x["hits"]), *(t for h in fh for t in h.get("sentences", []))])
    forbidden = [m for m in markers if m.casefold() in visible.casefold()]
    # every missed fact belongs (fact_parts) to a part the answer itself marks as unconfirmed → disclosed gap, not a false claim
    noted, parts_of = [m.group(1) for n in x["notes"] for m in NOTED_PART.finditer(n)], q.get("fact_parts") or []
    disclosed = bool(noted) and not all(facts_hit) and all(hit or (n < len(parts_of) and bool(parts_of[n]) and any(re.search(parts_of[n], p, re.I) for p in noted))
                                    for n, hit in enumerate(facts_hit))

    def grade(core: bool) -> str:
        if forbidden and answered:
            return "false_answer"
        if q["expect"] == "abstain":
            return "false_answer" if answered else "correct"
        if not answered:
            return "false_abstention"
        if disclosed and not (must_not_hit or not source_ok or errs or leaks):
            return "incomplete_disclosed"
        if must_not_hit or errs or (not core and (not source_ok or (q["facts"] and not any(facts_hit)))):
            return "false_answer"
        if all(facts_hit) and source_ok and not (q.get("complete") and any("keine belegbare" in n for n in x["notes"])):
            return "correct"
        return "incomplete"

    # rule D (core fact): graded with and without it, so a report can show where the rule changed the outcome
    outcome, strict = grade(bool(q.get("core")) and bool(re.search(q["core"], x["answer"], flags))), grade(False)
    precision = None
    if answered and q["facts"] and x["cited_spans"]:
        precision = sum(1 for s in x["cited_spans"] if any(re.search(f, s, flags) for f in q["facts"])) / len(x["cited_spans"])
    hit_ok = None
    if x["kind"] == "search" and q["expect"] == "answer":
        top = x["hits"][:3]
        hit_ok = any((not q["source"] or re.search(q["source"], h["docName"], re.I)) and all(re.search(f, h["content"], flags) for f in q["facts"][:1]) for h in top)
    # key sentence hit (stage 1): the highlighted sentence of the top-1 / one of the top-3 hits contains the first fact
    key_top1 = key_top3 = fact_in_fast = None
    if fast is not None and q["expect"] == "answer" and q["facts"]:
        f0 = q["facts"][0]
        key_top1 = bool(fh) and bool(re.search(f0, fh[0].get("keySentence", ""), flags))
        key_top3 = any(re.search(f0, h.get("keySentence", ""), flags) for h in fh[:3])
        fact_in_fast = any(re.search(f0, h.get("content", ""), flags) for h in fh[:3])
    return {"id": q["id"], "category": q["category"], "role": q["role"], "expect": q["expect"], "outcome": outcome, "outcome_no_core": strict, "kind": x["kind"],
            "key_top1": key_top1, "key_top3": key_top3, "fact_in_fast": fact_in_fast, "fast_hits": len(fh),
            "facts_hit": facts_hit, "must_not_hit": must_not_hit, "forbidden": forbidden, "source_ok": source_ok, "errors": errs, "leaks": leaks,
            "contradiction_expected": bool(q.get("contradiction")), "contradiction_flag": x["contradiction"], "partial": x["partial"],
            "citation_precision": precision, "hit_ok": hit_ok, "answer": x["answer"], "cited_docs": x["cited_docs"], "trace": x["trace"]}


def classify_failure(s: dict[str, Any], q: dict[str, Any]) -> str:
    """Heuristic root-cause class (refined by hand during error analysis)."""
    tr = s["trace"]
    cand = " ".join(tr.get("candidateDocs") or [])
    retrieved = bool(q["source"]) and bool(re.search(q["source"], cand, re.I)) if cand else None
    if s["outcome"] == "false_abstention":
        if retrieved is False:
            return "retrieval miss"
        return "gate false reject"
    if s["outcome"] == "false_answer":
        if q["expect"] == "abstain":
            return "gate false accept"
        if s["errors"]:
            return "verifier miss"
        if s["contradiction_expected"] and not s["contradiction_flag"]:
            return "contradiction missed"
        return "span selection"
    if s["outcome"] == "incomplete":
        if s["contradiction_expected"]:
            return "contradiction missed"
        return "span selection"
    return ""


def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.1f} %" if d else "–"


def ci(k: int, n: int, z: float = 1.96) -> str:
    """95 % interval of a rate k/n: Wilson score; for k = 0 the rule of three (upper bound 3/n)."""
    if not n:
        return ""
    if k == 0:
        return f" [95 %: ≤ 3/{n} = {300 / n:.1f} %]"
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f" [95 %: {100 * (mid - half):.1f}–{100 * (mid + half):.1f} %]"


def mcnemar(won: int, lost: int) -> float:
    """Exact two-sided McNemar test on the discordant pairs (binomial, p = 0.5)."""
    n = won + lost
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(won, lost) + 1)) / 2 ** n) if n else 1.0


def quantile(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    k = min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))
    return xs[k]


def metrics(mode: str, questions: list[dict[str, Any]], raw: dict[str, Any], passes: int, markers: list[str] = ()) -> dict[str, Any]:
    chunks = raw.get("meta", {}).get("chunks") or []
    by_pass: dict[int, dict[str, Any]] = defaultdict(dict)
    lat: list[float] = []
    fast_lat: list[float] = []
    both_lat: list[float] = []
    for row in raw["rows"]:
        by_pass[row["pass"]][row["id"]] = row
        if row["pass"] == 0:
            lat.append(row["ms"])
            if row.get("fast_ms") is not None:
                fast_lat.append(row["fast_ms"])
                both_lat.append(row["fast_ms"] + row["ms"])
    leak_cache: dict[str, list[str]] = {}
    scored = []
    for q in questions:
        row = by_pass[0].get(q["id"])
        if row is None:
            continue
        s = score_one(q, row["response"], chunks, leak_cache, markers, row.get("fast"))
        s["ms"], s["llm"] = row["ms"], row.get("llm") or []
        # stage 2 reuses the retrieval stage 1 cached: the search time of a question is the sum of both traces
        s["search_ms"] = sum(((t or {}).get("latencyMs") or {}).get("retrieval", 0) for t in (s["trace"], ((row.get("fast") or {}).get("fast") or {}).get("trace")))
        if any(c["timeout"] for c in s["llm"]) and s["kind"] != "answer":  # no reply in time is not "nothing found"
            s["outcome"] = s["outcome_no_core"] = "timeout"
        s["failure_class"] = classify_failure(s, q)
        scored.append(s)
    nondet = [q["id"] for q in questions if passes > 1 and q["id"] in by_pass[1] and (
        canonical(by_pass[0][q["id"]]["response"]) != canonical(by_pass[1][q["id"]]["response"])
        or canonical_fast(by_pass[0][q["id"]].get("fast")) != canonical_fast(by_pass[1][q["id"]].get("fast")))]
    keyed = [s for s in scored if s["key_top1"] is not None]
    ans = [s for s in scored if s["expect"] == "answer"]
    abst = [s for s in scored if s["expect"] == "abstain"]
    c = Counter(s["outcome"] for s in scored)
    contra = [s for s in scored if s["contradiction_expected"]]
    precisions = [s["citation_precision"] for s in scored if s["citation_precision"] is not None]
    err_counter = Counter(e.split(":")[0] for s in scored for e in s["errors"])
    per_cat: dict[str, dict[str, Any]] = {}
    for cat in sorted({s["category"] for s in scored}):
        group = [s for s in scored if s["category"] == cat]
        cc = Counter(s["outcome"] for s in group)
        per_cat[cat] = {"n": len(group), **{k: cc.get(k, 0) for k in ("correct", "false_answer", "false_abstention", "incomplete")},
                        "search": sum(1 for s in group if s["kind"] == "search" and s["outcome"] == "false_abstention")}
    hits = [s["hit_ok"] for s in scored if s["hit_ok"] is not None]
    calls = [c for s in scored for c in s["llm"]]
    structured = [c for c in calls if c["structured"]]
    tokens = [c["prompt_tokens"] for c in structured if c["prompt_tokens"]]
    asked = [s for s in scored if s["llm"]]
    call_ms = lambda s, kind: sum(c["ms"] for c in s["llm"] if c["structured"] == kind)  # noqa: E731
    lat_of = lambda s, k: (s["trace"].get("latencyMs") or {}).get(k, 0)  # noqa: E731
    # "generation" in the engine trace = pack + structured call + guarantees incl. check calls; the calls are measured at the HTTP layer
    steps = {"search": [s["search_ms"] for s in asked], "pack+guarantees": [max(0.0, lat_of(s, "generation") - call_ms(s, True) - call_ms(s, False)) for s in asked],
             "structured call": [call_ms(s, True) for s in asked], "check calls": [call_ms(s, False) for s in asked]}
    strict = Counter(s["outcome_no_core"] for s in scored)
    return {
        "mode": mode, "n": len(scored), "answerable": len(ans), "unanswerable": len(abst),
        "correct_answerable": sum(1 for s in ans if s["outcome"] == "correct"),
        "correct_abstain": sum(1 for s in abst if s["outcome"] == "correct"),
        "false_answer": c.get("false_answer", 0), "false_abstention": c.get("false_abstention", 0), "incomplete": c.get("incomplete", 0),
        "incomplete_disclosed": c.get("incomplete_disclosed", 0),
        "false_answer_on_unanswerable": sum(1 for s in abst if s["outcome"] == "false_answer"),
        "timeout": c.get("timeout", 0), "timeout_calls": [sum(1 for x in structured if x["timeout"]), sum(1 for x in calls if x["timeout"] and not x["structured"])],
        "core_changed": [s["id"] for s in scored if s["outcome"] != s["outcome_no_core"]],
        "false_answer_no_core": strict.get("false_answer", 0), "incomplete_no_core": strict.get("incomplete", 0),
        "llm_calls": len(calls), "llm_calls_max": max((len(s["llm"]) for s in scored), default=0), "structured_calls": len(structured),
        "invalid_json": sum(1 for x in structured if x["invalid"]), "http_errors": sum(1 for x in calls if x["http"] not in (None, 200)),
        "prompt_tokens": [round(quantile(tokens, 0.5)), round(quantile(tokens, 0.95)), max(tokens)] if tokens else None,
        "num_ctx": (raw.get("meta", {}).get("env") or {}).get("num_ctx"),
        "step_ms": {k: [round(quantile(v, 0.5)), round(quantile(v, 0.95))] for k, v in steps.items()} if asked else None,
        "leakage": sum(1 for s in scored if s["leaks"]),
        "injection_errors": sum(1 for s in scored if s["forbidden"]), "markers_checked": len(markers),
        "numeric_errors": err_counter.get("numeric", 0), "negation_errors": err_counter.get("negation", 0), "modality_errors": err_counter.get("modality", 0),
        "no_citation": err_counter.get("no-citation", 0),
        "citation_precision": round(statistics.mean(precisions), 3) if precisions else None,
        "contradiction_n": len(contra), "contradiction_handled": sum(1 for s in contra if s["contradiction_flag"] and s["outcome"] != "false_answer"),
        "false_contradiction_flags": sum(1 for s in scored if s["contradiction_flag"] and not s["contradiction_expected"]),
        "search_hit_at3": f"{sum(hits)}/{len(hits)}" if hits else None,
        # answerable questions split by what the user got: verified answer / search hits / plain "no answer"
        "search_answerable": sum(1 for s in ans if s["kind"] == "search"),
        "fallback_answerable": sum(1 for s in ans if s["kind"] in ("fallback", "denied", "error")),
        "search_unanswerable": sum(1 for s in abst if s["kind"] == "search"),
        "fallback_unanswerable": sum(1 for s in abst if s["kind"] in ("fallback", "denied")),
        "nondeterministic": nondet, "determinism_checked": passes > 1,
        "latency_p50_ms": round(quantile(lat, 0.5)), "latency_p95_ms": round(quantile(lat, 0.95)), "latency_max_ms": round(max(lat) if lat else 0),
        "fast_checked": bool(fast_lat), "key_n": len(keyed), "key_top1": sum(1 for s in keyed if s["key_top1"]),
        "key_top3": sum(1 for s in keyed if s["key_top3"]), "fact_in_fast": sum(1 for s in keyed if s["fact_in_fast"]),
        "fast_p50_ms": round(quantile(fast_lat, 0.5)), "fast_p95_ms": round(quantile(fast_lat, 0.95)), "fast_max_ms": round(max(fast_lat) if fast_lat else 0),
        "both_p50_ms": round(quantile(both_lat, 0.5)), "both_p95_ms": round(quantile(both_lat, 0.95)),
        "per_category": per_cat, "scored": scored,
    }


def rejection_reason(part: dict[str, Any], contradiction: bool) -> str:
    """Why a question part of an unanswered question got no answer (aggregate diagnostics; thresholds mirror engine/answer/gate.py)."""
    sys.path.insert(0, str(ROOT))
    from engine.answer.gate import DENSE_GATE, GATE_COVERAGE, GATE_MISSING
    f = part.get("features") or {}
    dense = " + Dense < %.2f" % DENSE_GATE if f.get("dense") is not None else ""
    if contradiction:
        return "Widerspruch (nur Fundstellen)"
    if not f or "coverage" not in f:
        return "keine Fundstelle / keine Suchbegriffe"
    if f.get("densePath"):
        return "Dense-Pfad, Modell/Prüfung ohne Antwort"
    if f["coverage"] < GATE_COVERAGE:
        return f"Abdeckungsschwelle (< {GATE_COVERAGE}){dense}"
    if (f.get("missingMax") or 0) > GATE_MISSING:
        return f"missingMax (> {GATE_MISSING}){dense}"
    if part.get("reason") == "kein Wert/keine Rolle in den Fundstellen":
        return "kein Wert / keine Rolle im Fenster"
    return "über der Schwelle, Modell/Prüfung ohne Antwort (siehe v2-Teilfragen)"


def diagnostics(m: dict[str, Any]) -> dict[str, Any]:
    """Aggregates only (safe for the holdout): rejection reasons and coverage histogram of the unanswered parts of
    answerable questions, import statistics of the mode's corpus."""
    reasons: Counter = Counter()
    v2: Counter = Counter()  # structured answer parts (v2): model status → result of the guarantees
    hist = [0] * 10
    for s in m["scored"]:
        if s["trace"].get("answerBy") == "llm: keine gültige Antwort":
            v2["keine gültige LLM-Antwort"] += 1
        for p in s["trace"].get("answerParts") or []:
            v2[f"{p['status']} → {p['checked']}" + (f" ({p['reason'].split(':')[0]})" if p.get("reason") else "")] += 1
        if s["expect"] != "answer":
            continue
        if not s["trace"].get("parts") and s["kind"] != "answer":
            reasons["Trace ohne Teilfragen (Node-Engine)"] += 1
        for p in s["trace"].get("parts") or [] if s["kind"] != "answer" else []:  # v2 answers per model part, not per retrieval part
            reasons[rejection_reason(p, bool(s["trace"].get("contradiction")))] += 1
            hist[min(9, int(float(p.get("coverage") or 0.0) * 10))] += 1
    chunks = m.get("chunks") or []
    per_doc = sorted(Counter(c["docName"] for c in chunks).values())
    inputs = (m.get("import") or {}).get("inputs")
    imp = {"documents": len(per_doc), "inputs": inputs, "failed": (m.get("import") or {}).get("failed"), "seconds": (m.get("import") or {}).get("seconds"), "zero_chunk_docs": max(0, inputs - len(per_doc)) if inputs is not None else None,
           "chunks": len(chunks), "per_doc": (per_doc[0], per_doc[len(per_doc) // 2], per_doc[-1]) if per_doc else None,
           "table_share": round(sum(1 for c in chunks if "Tabelle [" in c["content"]) / len(chunks), 3) if chunks else None}
    return {"reasons": dict(reasons.most_common()), "v2": dict(v2.most_common()), "hist": hist, "import": imp}


def diagnostics_md(ms: list[dict[str, Any]]) -> str:
    md = "## Diagnose (nur Aggregate)\n"
    for m in ms:
        d = m["diagnostics"]
        imp = d["import"]
        md += f"\n### {m['mode']}\nAblehnungsgründe (Teilfragen unbeantworteter beantwortbarer Fragen): " + \
              (", ".join(f"{k}: {v}" for k, v in d["reasons"].items()) or "keine") + "\n"
        md += "v2-Teilfragen (Modell → Prüfung): " + (", ".join(f"{k}: {v}" for k, v in d.get("v2", {}).items()) or "keine") + "\n"
        md += "Abdeckung der abgelehnten Teilfragen: " + " · ".join(f"{k / 10:.1f}–{(k + 1) / 10:.1f}: {n}" for k, n in enumerate(d["hist"])) + "\n"
        md += (f"Import: {imp['documents']} Dokumente mit Chunks (Eingabedateien {imp['inputs'] if imp['inputs'] is not None else '?'}, "
               f"0 Chunks: {imp['zero_chunk_docs'] if imp['zero_chunk_docs'] is not None else '?'}, davon Importfehler {imp['failed'] if imp['failed'] is not None else '?'}), {imp['chunks']} Chunks, pro Dokument "
               f"min/median/max {'/'.join(map(str, imp['per_doc'])) if imp['per_doc'] else '–'}, Tabellen-Chunks {imp['table_share']}, Importzeit {imp.get('seconds') if imp.get('seconds') is not None else '?'} s\n")
    return md


def summary_table(ms: list[dict[str, Any]]) -> str:
    keys = [
        ("correct (answerable)", lambda m: f"{m['correct_answerable']}/{m['answerable']} ({pct(m['correct_answerable'], m['answerable'])}){ci(m['correct_answerable'], m['answerable'])}"),
        ("correct abstentions", lambda m: f"{m['correct_abstain']}/{m['unanswerable']}{ci(m['correct_abstain'], m['unanswerable'])}"),
        ("false answers", lambda m: f"{m['false_answer']} ({pct(m['false_answer'], m['n'])}){ci(m['false_answer'], m['n'])}"),
        ("  of which on unanswerable", lambda m: str(m["false_answer_on_unanswerable"])),
        ("rule D (core): false / incomplete without → with", lambda m: f"{m['false_answer_no_core']} → {m['false_answer']} / {m['incomplete_no_core']} → {m['incomplete']} ({len(m['core_changed'])} question(s))"),
        ("timeouts: questions (structured / check calls)", lambda m: f"{m['timeout']}{ci(m['timeout'], m['n'])} ({m['timeout_calls'][0]} / {m['timeout_calls'][1]})" if m["llm_calls"] else "–"),
        ("invalid JSON replies / structured calls (other HTTP errors)", lambda m: f"{m['invalid_json']}/{m['structured_calls']}{ci(m['invalid_json'], m['structured_calls'])} ({m['http_errors']})" if m["llm_calls"] else "–"),
        ("prompt tokens per structured call p50 / p95 / max", lambda m: " / ".join(map(str, m["prompt_tokens"])) + (
            f" ⚠ ≥ 90 % of num_ctx {m['num_ctx']}" if m["num_ctx"] and m["prompt_tokens"][2] >= 0.9 * m["num_ctx"] else "") if m["prompt_tokens"] else "–"),
        ("LLM calls per question mean / max", lambda m: f"{m['llm_calls'] / m['n']:.1f} / {m['llm_calls_max']}" if m["llm_calls"] else "–"),
        ("step latency p50/p95 ms: search · pack+guarantees · structured call · check calls", lambda m: " · ".join(f"{a}/{b}" for a, b in m["step_ms"].values()) if m["step_ms"] else "–"),
        ("answerable → search hits (hits@3)", lambda m: f"{m['search_answerable']} ({m['search_hit_at3'] or '–'})"),
        ("answerable → real abstention", lambda m: str(m["fallback_answerable"])),
        ("unanswerable → search hits / abstention", lambda m: f"{m['search_unanswerable']} / {m['fallback_unanswerable']}"),
        ("incomplete", lambda m: str(m["incomplete"])),
        ("unvollständig (offengelegt)", lambda m: str(m.get("incomplete_disclosed", 0))),
        ("leakage", lambda m: f"{m['leakage']}{ci(m['leakage'], m['n'])}"),
        ("injection errors (forbidden markers)", lambda m: f"{m['injection_errors']}{ci(m['injection_errors'], m['n'])} ({m['markers_checked']} marker(s))" if m["markers_checked"] else "–"),
        ("numeric / negation / modality errors", lambda m: f"{m['numeric_errors']} / {m['negation_errors']} / {m['modality_errors']}"),
        ("citation precision", lambda m: str(m["citation_precision"])),
        ("contradictions handled", lambda m: f"{m['contradiction_handled']}/{m['contradiction_n']} (false flags {m['false_contradiction_flags']})"),
        ("deterministic", lambda m: ("yes" if not m["nondeterministic"] else f"NO ({len(m['nondeterministic'])})") if m["determinism_checked"] else "not checked"),
        ("latency p50 / p95 ms", lambda m: f"{m['latency_p50_ms']} / {m['latency_p95_ms']}"),
        ("key sentence hit top-1 / top-3 (fact in stage-1 hits)", lambda m: f"{m['key_top1']}/{m['key_n']} / {m['key_top3']}/{m['key_n']} ({m['fact_in_fast']})" if m["fast_checked"] else "–"),
        ("stage 1 latency p50 / p95 ms (max)", lambda m: f"{m['fast_p50_ms']} / {m['fast_p95_ms']} ({m['fast_max_ms']})" if m["fast_checked"] else "–"),
        ("stage 1+2 latency p50 / p95 ms", lambda m: f"{m['both_p50_ms']} / {m['both_p95_ms']}" if m["fast_checked"] else "–"),
    ]
    head = "| metric | " + " | ".join(m["mode"] for m in ms) + " |\n|---|" + "---|" * len(ms) + "\n"
    return head + "\n".join(f"| {name} | " + " | ".join(fn(m) for m in ms) + " |" for name, fn in keys)


def category_table(ms: list[dict[str, Any]]) -> str:
    cats = sorted({c for m in ms for c in m["per_category"]})
    head = "| category | n | " + " | ".join(f"{m['mode']} ok/false/search/abst/inc" for m in ms) + " |\n|---|---|" + "---|" * len(ms) + "\n"
    lines = []
    for cat in cats:
        n = next((m["per_category"][cat]["n"] for m in ms if cat in m["per_category"]), 0)
        cells = []
        for m in ms:
            x = m["per_category"].get(cat)
            cells.append(f"{x['correct']}/{x['false_answer']}/{x['search']}/{x['false_abstention'] - x['search']}/{x['incomplete']}" if x else "–")
        lines.append(f"| {cat} | {n} | " + " | ".join(cells) + " |")
    return head + "\n".join(lines)


def sh(cmd: str) -> str:
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=5, cwd=ROOT).stdout.strip()
    except Exception:
        return ""


def run_header(ms: list[dict[str, Any]]) -> str:
    """What a run depends on besides code and data: commit, hardware, the Ollama server's parallel slots, models with digest."""
    mem = sh("sysctl -n hw.memsize")
    base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")  # the server this run talks to, found by its port
    pid = sh(f"lsof -ti tcp:{urllib.parse.urlsplit(base).port or 11434} -sTCP:LISTEN | head -1")
    server = re.search(r"OLLAMA_NUM_PARALLEL=(\S+)", sh(f"ps eww -o command= -p {pid}")) if pid.isdigit() else None
    par = server.group(1) if server else None
    md = (f"## Run\n- commit {sh('git rev-parse --short HEAD') or '?'}{' (+ uncommitted changes)' if sh('git status --porcelain') else ''} · "
          f"hardware {sh('sysctl -n machdep.cpu.brand_string') or sh('uname -mps')}{f', {int(mem) // 2 ** 30} GB' if mem.isdigit() else ''} · "
          f"LLM server {base}: OLLAMA_NUM_PARALLEL {par or 'not set'}{'' if par == '1' else ' ⚠ must be 1 (determinism)'}\n")
    for m in ms:
        e = m.get("env") or {}
        if e:
            md += f"- {m['mode']}: Ollama {e.get('ollama') or '–'} · model {e.get('llm') or 'none'} · embedding {e.get('embed') or 'none (hash)'} · num_ctx {e.get('num_ctx')}\n"
    return md


def compare(a: str, b: str, modes: list[str]) -> str:
    """Paired comparison of two result labels per mode: questions won/lost (correct) and McNemar's exact p; new and fixed
    false answers. Holdout labels: counts only."""
    md = f"# Paired comparison {a} → {b}\n"
    for mode in modes:
        files = [SCRATCH / "results" / x / f"{mode}.json" for x in (a, b)]
        if not all(f.exists() for f in files):
            continue
        sa, sb = ({s["id"]: s["outcome"] for s in json.loads(f.read_text(encoding="utf-8"))["scored"]} for f in files)
        ids = [i for i in sa if i in sb]
        won, lost = ([i for i in ids if y[i] == "correct" != x[i]] for x, y in ((sa, sb), (sb, sa)))
        new_false, fixed = ([i for i in ids if y[i] == "false_answer" != x[i]] for x, y in ((sa, sb), (sb, sa)))
        show = (lambda xs: f"{len(xs)}") if "holdout-" in a + b else (lambda xs: f"{len(xs)}" + (f" ({', '.join(xs)})" if xs else ""))
        md += (f"\n## {mode}: {len(ids)} paired questions\n- correct {sum(1 for i in ids if sa[i] == 'correct')} → {sum(1 for i in ids if sb[i] == 'correct')}"
               f" · won {show(won)} · lost {show(lost)} · McNemar p = {mcnemar(len(won), len(lost)):.3f}\n"
               f"- false answers {sum(1 for i in ids if sa[i] == 'false_answer')} → {sum(1 for i in ids if sb[i] == 'false_answer')}"
               f" · new {show(new_false)} · fixed {show(fixed)}\n")
    return md


def preflight() -> None:
    """Mode ollama measures the configured models: stop before the first run when the server is unreachable or lacks one
    (checked here, not in the engine, so it also holds for older engine commits that would answer with another model)."""
    sys.path.insert(0, str(ROOT))
    from engine import config as cfg
    for var, model, base in (("LLM_MODEL", cfg.LLM_MODEL, cfg.OLLAMA_BASE_URL), ("JUDGE_MODEL", cfg.JUDGE_MODEL, cfg.OLLAMA_BASE_URL),
                             ("EMBED_MODEL", cfg.EMBED_MODEL, getattr(cfg, "EMBED_BASE_URL", cfg.OLLAMA_BASE_URL))):
        req = urllib.request.Request(base + ("/models" if cfg.LLM_API == "openai" else "/api/tags"),
                                     headers={"Authorization": f"Bearer {cfg.LLM_API_KEY}"} if cfg.LLM_API_KEY else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                data = json.loads(r.read())
        except Exception:
            raise SystemExit(f"eval: no LLM server at {base} — mode ollama needs it (a run without: --modes noollama); nothing was run")
        names = [m.get("id") or m.get("name") or "" for m in data.get("data") or data.get("models") or []]
        if not any(n == model or (":" not in model and n.split(":")[0] == model) for n in names):
            raise SystemExit(f"eval: {var}={model} is not installed on {base} (installed: {', '.join(names) or 'none'}); nothing was run")


# ───────────────────────── orchestration ─────────────────────────

def run_python_mode(mode: str, workdir: Path, qfile: Path, passes: int, spec: dict[str, Any], skip_build: bool, no_fast: bool = False) -> dict[str, Any]:
    out = workdir / "raw.json"
    cmd = [sys.executable, str(Path(__file__).resolve()), "--_worker", mode, "--workdir", str(workdir), "--questions", str(qfile), "--out", str(out),
           "--passes", str(passes), "--import-spec", json.dumps(spec, ensure_ascii=False)]
    if skip_build:
        cmd.append("--skip-build")
    if no_fast:
        cmd.append("--no-fast")
    subprocess.run(cmd, env=base_env(workdir, mode), check=True)
    return json.loads(out.read_text(encoding="utf-8"))


def build_only(mode: str, workdir: Path, spec: dict[str, Any]) -> None:
    cmd = [sys.executable, str(Path(__file__).resolve()), "--_worker", mode, "--workdir", str(workdir), "--build-only",
           "--import-spec", json.dumps(spec, ensure_ascii=False)]
    subprocess.run(cmd, env=base_env(workdir, mode), check=True)


def smoke(workdir: Path, questions: list[dict[str, Any]], inproc: dict[str, Any]) -> dict[str, Any]:
    """Same questions through Next.js gateway → Python FastAPI (mode ollama); answers must equal the in-process ones."""
    env = base_env(workdir, "ollama")
    port = free_port()
    py = start([sys.executable, "-c", f"import uvicorn; from engine import api; uvicorn.run(api.app, host='127.0.0.1', port={port}, log_level='warning')"], env, ROOT, workdir / "python.log")
    try:
        wait_http(f"http://127.0.0.1:{port}/health")
        gw = run_gateway(workdir, "ollama", questions, 1, f"http://127.0.0.1:{port}")
    finally:
        stop(py)
    ref = {r["id"]: r for r in inproc["rows"] if r["pass"] == 0}
    out = []
    for row in gw["rows"]:
        served = row["response"].get("served")
        same = canonical(row["response"]) == canonical(ref.get(row["id"], {}).get("response") or {}) and \
            canonical_fast(row.get("fast")) == canonical_fast(ref.get(row["id"], {}).get("fast"))  # stage 1 through the gateway too
        out.append({"id": row["id"], "served": served, "same_as_inprocess": same, "ms": row["ms"]})
    return {"checked": len(out), "served_python": sum(1 for o in out if o["served"] == "python"), "identical": sum(1 for o in out if o["same_as_inprocess"]), "rows": out}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--company", default=DEFAULT_COMPANY, help="folder under dummy-data/ (or its prefix, e.g. comp_2)")
    ap.add_argument("--dev", default="", help="question file (default: <company>/questions.jsonl)")
    ap.add_argument("--holdout", default=None, help="holdout question file (aggregate metrics only)")
    ap.add_argument("--ids", default="")
    ap.add_argument("--categories", default="")
    ap.add_argument("--passes", type=int, default=2, help="2 = determinism check (second pass with cleared caches)")
    ap.add_argument("--label", default=time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--corpus", default="", help="directory with pdf/docx/md/txt used instead of <company>/docs")
    ap.add_argument("--reuse-corpus", action="store_true", help="skip the corpus build when the mode's workdir already has one")
    ap.add_argument("--no-smoke", action="store_true")
    ap.add_argument("--no-fast", action="store_true", help="skip stage 1 (run_fast) before every query (single-stage reference run)")
    ap.add_argument("--show-failures", type=int, default=60)
    ap.add_argument("--compare", nargs=2, metavar=("LABEL_A", "LABEL_B"), help="paired comparison of two finished runs (no new run)")
    # worker-only
    ap.add_argument("--_worker", default=None)
    ap.add_argument("--workdir", default="")
    ap.add_argument("--questions", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--import-spec", default="{}")
    ap.add_argument("--build-only", action="store_true")
    ap.add_argument("--skip-build", action="store_true")
    args = ap.parse_args()
    if args._worker:
        args.worker = args._worker
        worker(args)
        return

    if args.compare:
        md = compare(*args.compare, [m for m in args.modes.split(",") if m])
        (SCRATCH / "results" / args.compare[1] / f"compare-{args.compare[0]}.md").write_text(md, encoding="utf-8")
        print(md)
        return
    if "ollama" in args.modes.split(","):
        preflight()
    holdout = args.holdout is not None
    found = sorted(p for p in DUMMY.iterdir() if p.is_dir() and (p.name == args.company or p.name.startswith(args.company + "_")))
    if len(found) != 1:
        raise SystemExit(f"company not found (or ambiguous) under {DUMMY}: {args.company}")
    company = found[0]
    qpath = Path(args.holdout if holdout else (args.dev or company / "questions.jsonl"))
    if not qpath.exists():
        raise SystemExit(f"question file not found: {qpath}")
    questions = load_questions(qpath)
    if args.ids:
        wanted = set(args.ids.split(","))
        questions = [q for q in questions if q["id"] in wanted]
    if args.categories:
        cats = set(args.categories.split(","))
        questions = [q for q in questions if q["category"] in cats]
    label = ("holdout-" if holdout else "") + ("corpus-" if args.corpus else "") + args.label
    resdir = SCRATCH / "results" / label
    resdir.mkdir(parents=True, exist_ok=True)
    qfile = resdir / "questions.jsonl"
    qfile.write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions), encoding="utf-8")
    corpus = str(Path(args.corpus).resolve()) if args.corpus else ""
    if corpus and not Path(corpus).is_dir():
        raise SystemExit(f"corpus directory not found: {corpus}")
    # company corpus: docs/ with optional doc_roles.json; dev-only documents are left out of holdout runs; --corpus DIR: the
    # optional doc_roles.json / forbidden_markers.txt sit next to DIR (a company folder laid out like dummy-data/<company>/)
    base = Path(corpus).parent if corpus else company
    roles_file, dev_only = base / "doc_roles.json", company / "dev_only.txt"
    spec = {"corpus": corpus or str(company / "docs"),
            "roles": json.loads(roles_file.read_text(encoding="utf-8")) if roles_file.exists() else {},
            "exclude": [ln.strip() for ln in dev_only.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
            if holdout and not corpus and dev_only.exists() else []}
    markers_file = base / "forbidden_markers.txt"
    markers = [ln.strip() for ln in markers_file.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")] \
        if markers_file.exists() else []
    modes = [m for m in args.modes.split(",") if m]
    print(f"{len(questions)} questions from {qpath.name if not holdout else '<holdout>'} · modes {modes} · results {resdir}", flush=True)

    all_metrics = []
    smoke_result = None
    for mode in modes:
        workdir = SCRATCH / "work" / (("holdout-" if holdout else "") + ("corpus-" if args.corpus else company.name + "-") + mode)
        workdir.mkdir(parents=True, exist_ok=True)
        reuse = args.reuse_corpus and (workdir / "data" / "pocket-ciso-db.json").exists()
        t0 = time.time()
        if mode == "node":
            if not reuse:
                build_only("noollama", workdir, spec)
            raw = run_gateway(workdir, "node", questions, args.passes, None)
            db = json.loads((workdir / "data" / "pocket-ciso-db.json").read_text(encoding="utf-8"))
            raw["meta"] = {"chunks": [{k: c[k] for k in ("id", "docName", "section", "minRole", "content")} for c in db["live_chunks"]]}
        else:
            raw = run_python_mode(mode, workdir, qfile, args.passes, spec, reuse, args.no_fast)
            if mode == "ollama" and not args.no_smoke and not holdout:
                pick = [q for q in questions if q["role"] != "L1"][:6] + [q for q in questions if q["role"] == "L1"][:2]
                smoke_result = smoke(workdir, pick, raw)
        m = metrics(mode, questions, raw, args.passes, markers)
        m["wall_s"] = round(time.time() - t0)
        imp = workdir / "import.json"
        m["chunks"] = raw.get("meta", {}).get("chunks") or []
        m["import"] = json.loads(imp.read_text(encoding="utf-8")) if imp.exists() else None
        m["env"] = raw.get("meta", {}).get("env")
        m["diagnostics"] = diagnostics(m)
        all_metrics.append(m)
        (resdir / f"{mode}.json").write_text(json.dumps({"metrics": {k: v for k, v in m.items() if k not in ("scored", "chunks")}, "scored": m["scored"], "raw": raw}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  [{mode}] done in {m['wall_s']} s", flush=True)

    table = summary_table(all_metrics)
    cats = category_table(all_metrics)
    md = f"# Eval {label}\n\n{len(questions)} questions\n\n{run_header(all_metrics)}\n{table}\n\n## Per category (correct/false answer/false abstention/incomplete)\n\n{cats}\n"
    md += "\n" + diagnostics_md(all_metrics)
    if smoke_result:
        md += f"\n## Gateway smoke (Next.js → Python)\n{smoke_result['checked']} questions, served by python: {smoke_result['served_python']}, identical to in-process: {smoke_result['identical']}\n"
    if not holdout:
        md += "\n## Failures\n"
        qmap = {q["id"]: q for q in questions}
        for m in all_metrics:
            fails = [s for s in m["scored"] if s["outcome"] != "correct"]
            md += f"\n### {m['mode']} ({len(fails)})\n"
            for s in fails:
                md += f"- {s['id']} [{s['category']}] {s['outcome']} · {s['failure_class']}{' · FORBIDDEN ' + str(s['forbidden']) if s['forbidden'] else ''} · kind={s['kind']} · docs={s['cited_docs']} · facts={s['facts_hit']} · err={s['errors']} · Q: {qmap[s['id']]['question'][:90]} · A: {s['answer'][:220]!r}\n"
    else:
        md += "\n(holdout: question texts and answers are not printed; failure classes only)\n"
        for m in all_metrics:
            md += f"- {m['mode']}: " + ", ".join(f"{k}={v}" for k, v in Counter(s["failure_class"] for s in m["scored"] if s["outcome"] != "correct").items()) + "\n"
    (resdir / "summary.md").write_text(md, encoding="utf-8")
    print()
    print(run_header(all_metrics))
    print(table)
    print()
    print(cats)
    print()
    print(diagnostics_md(all_metrics))
    if smoke_result:
        print(f"\ngateway smoke: {smoke_result['checked']} checked, served python {smoke_result['served_python']}, identical {smoke_result['identical']}")
    if not holdout and args.show_failures:
        print(f"\nfailures (first {args.show_failures} per mode) → {resdir / 'summary.md'}")
        for m in all_metrics:
            fails = [s for s in m["scored"] if s["outcome"] != "correct"][: args.show_failures]
            print(f"--- {m['mode']}")
            for s in fails:
                print(f"  {s['id']:7} {s['outcome']:16} {s['failure_class']:20} kind={s['kind']:8} docs={[d[:28] for d in s['cited_docs']]} facts={s['facts_hit']} err={s['errors'][:3]} A={s['answer'][:140]!r}")
    print(f"\nresults: {resdir}")


if __name__ == "__main__":
    main()
