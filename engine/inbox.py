"""Zero-touch connector: watched inbox folder → staging queue (manual trigger and optional background thread)."""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Any

from .config import (
    AUTO_SYNC, AUTO_SYNC_SECONDS, ApiError, CONNECTOR_ACTOR, CONNECTOR_AUTHOR, INBOX_DIR, MAX_UPLOAD_BYTES,
)
from .ingest.isolated import parse_upload
from .ingest.parse import ALLOWED_EXT, safe_doc_name
from .llm import engine_label
from .staging import _name_taken, drop_stale_connector_drafts, name_words, same_series, stage_document, stale_connector_draft
from .store import append_audit, authorize, locked_db, read_db


INTERRUPTED: dict[str, int] = {}  # hash → how often reading was interrupted; not stored, so a restart tries the file again
MAX_INTERRUPTIONS = 3
INBOX_LOCK = threading.Lock()  # manual trigger and background thread must never stage the same file twice


def _inbox_files() -> list[Path]:
    if not INBOX_DIR.is_dir():
        return []
    return sorted(
        p for p in INBOX_DIR.iterdir()
        if p.is_file() and not p.is_symlink() and not p.name.startswith(".") and p.suffix.lower() in ALLOWED_EXT
    )


def _remember_ingested(file: str, digest: str, doc_name: str) -> None:
    with locked_db() as db:
        drop_stale_connector_drafts(db, doc_name)
        db["meta"].setdefault("ingestedFiles", {})[file] = digest


def _remember_failed(file: str, digest: str, error: str, code: str = "") -> str:
    """The file itself is the problem: remembered with its hash and audited once, tried again only after it changes."""
    with locked_db() as db:
        db["meta"].setdefault("failedFiles", {})[file] = {"sha256": digest, "error": error, **({"code": code} if code == "NAME_TAKEN" else {})}
        db["meta"].get("ingestedFiles", {}).pop(file, None)
        if drop_stale_connector_drafts(db, safe_doc_name(file)):  # it may come from another file of the same safe name: that one is read again
            for other in [f for f in db["meta"].get("ingestedFiles", {}) if safe_doc_name(f) == safe_doc_name(file)]:
                del db["meta"]["ingestedFiles"][other]
        append_audit(db, CONNECTOR_ACTOR["email"], CONNECTOR_ACTOR["role"], "INBOX_FAILED", file, "FAILED", "Nicht eingereicht" if code == "NAME_TAKEN" else error)  # L2 reads the audit
    return error


def _inbox_role(db: dict[str, Any], doc_name: str) -> str:
    """L3 when the file name belongs to an L3 document (live or pending): its new version keeps that role."""
    l3 = {c["docName"] for c in db["live_chunks"] if c["minRole"] == "L3"}
    l3 |= {d["docName"] for d in db["staged_diffs"] if d["status"] == "pending" and any(h["minRole"] == "L3" for h in d["hunks"])}
    return "L3" if any(same_series(n, doc_name) or name_words(n) == name_words(doc_name) for n in l3) else CONNECTOR_ACTOR["role"]


def _ingest_file(path: Path, trigger: str) -> tuple[str, Any]:
    """Dedupe by hash / pending diff, then stage. Returns ("staged", diff) | ("skipped", reason) | ("failed", error)."""
    name = path.name
    doc_name = safe_doc_name(name)
    size = path.stat().st_size
    big = size > MAX_UPLOAD_BYTES  # not read: remembered by its size
    data = b"" if big else path.read_bytes()
    digest = f"size:{size}" if big else hashlib.sha256(data).hexdigest()

    db = read_db()
    # a draft of this file compared with a live version that is gone: compared again; a rejected one is no longer pending and stays away
    refresh = any(stale_connector_draft(d, doc_name, db["live_chunks"]) for d in db["staged_diffs"])
    if not refresh and db["meta"].get("ingestedFiles", {}).get(name) == digest:
        return "skipped", "unverändert seit dem letzten Sync"
    if not refresh and any(d["status"] == "pending" and d["docName"] == doc_name for d in db["staged_diffs"]):
        return "skipped", "bereits in der Staging-Queue"
    known = db["meta"].get("failedFiles", {}).get(name)
    if known and known["sha256"] == digest and (known.get("code") != "NAME_TAKEN" or _name_taken(doc_name, [], db["live_chunks"])):
        return "failed", known["error"]  # same bytes fail the same way: not parsed again on every cycle
    if INTERRUPTED.get(digest, 0) >= MAX_INTERRUPTIONS:
        return "failed", f"Lesen {MAX_INTERRUPTIONS}-mal abgebrochen. Neuer Versuch nach einem Neustart der Engine oder einer Änderung der Datei."
    if big:
        return "failed", _remember_failed(name, digest, f"Datei größer als {MAX_UPLOAD_BYTES // 1024 // 1024} MB.")

    try:
        text = parse_upload(name, data)
        role = _inbox_role(db, doc_name)
        result = stage_document(
            None, doc_name=doc_name, text=text, min_role=role, author=CONNECTOR_AUTHOR,
            as_actor={**CONNECTOR_ACTOR, "role": role}, connector={"file": name, "sha256": digest, "trigger": trigger},
        )
    except ApiError as e:
        if e.code != "NO_CHANGES":
            if e.status < 500 and (e.status != 409 or e.code == "NAME_TAKEN"):  # the file itself is the problem (a 5xx or another 409 may pass: Ollama down, live version changed); remembered and audited once
                _remember_failed(name, digest, e.error, e.code)
            if e.code == "READING_INTERRUPTED":
                INTERRUPTED[digest] = INTERRUPTED.get(digest, 0) + 1
                if INTERRUPTED[digest] == MAX_INTERRUPTIONS:
                    with locked_db() as db:
                        append_audit(db, CONNECTOR_ACTOR["email"], CONNECTOR_ACTOR["role"], "INBOX_FAILED", name, "FAILED", e.error)
            return "failed", e.error
        _remember_ingested(name, digest, doc_name)
        return "skipped", "identisch mit der Live-Version"
    return "staged", result["diff"]


def sync_watched_inbox(token: str | None, *, system: bool = False) -> dict[str, Any]:
    """Scan the watched inbox (default data/inbox/; .pdf .docx .md .txt) and stage new/modified files for CISO approval.
    `system=True` is used by the background watcher (no user token); manual triggers require L2+."""
    if system:
        trigger = "Auto-Sync (Hintergrund-Thread)"
    else:
        with locked_db() as db:
            who = authorize(db, token, "L2", "sync_inbox", "watched_inbox")
        trigger = f"{who['email']} ({who['role']})"

    read_db()  # DB_NOT_READY / DB_CORRUPT surface as one clear error instead of one failure per file
    report: dict[str, Any] = {"inbox": "data/inbox", "scanned": 0, "staged": [], "skipped": [], "failed": [], "engineMode": engine_label()}
    with INBOX_LOCK:
        files = _inbox_files()
        report["scanned"] = len(files)
        for path in files:
            try:
                kind, detail = _ingest_file(path, trigger)
            except Exception as e:  # noqa: BLE001 — one broken file must not stop the cycle
                print(f"[pocket-ciso] watched_inbox {path.name}: {type(e).__name__}: {e}")
                kind, detail = "failed", "Datei konnte nicht verarbeitet werden."
            if kind == "staged":
                cut = next((c["quote"] for c in detail["conflicts"] if c.get("kind") == "truncated"), None)
                report["staged"].append({"file": path.name, "diffId": detail["id"], "conflicts": len(detail["conflicts"]), **({"truncated": cut} if cut else {}),
                                         **({"removedLines": detail["removedLines"]} if detail.get("removedLines") else {})})
            elif kind == "skipped":
                report["skipped"].append({"file": path.name, "reason": detail})
            else:
                report["failed"].append({"file": path.name, "error": detail})
    return {"ok": True, "report": report}


def start_inbox_watcher() -> threading.Event | None:
    """AUTO_SYNC=1 → daemon thread that runs sync_watched_inbox every AUTO_SYNC_SECONDS (default 30). Returns the stop event."""
    if not AUTO_SYNC:
        return None
    stop = threading.Event()

    def loop() -> None:
        last_error = ""
        while not stop.wait(AUTO_SYNC_SECONDS):
            try:
                out = sync_watched_inbox(None, system=True)
                last_error = ""
                if out["report"]["staged"]:
                    print(f"[pocket-ciso] auto-sync staged: {', '.join(x['file'] for x in out['report']['staged'])}")
            except Exception as e:  # noqa: BLE001 — e.g. DB not initialised yet; log each distinct problem once
                msg = f"{type(e).__name__}: {getattr(e, 'error', e)}"
                if msg != last_error:
                    print(f"[pocket-ciso] auto-sync waiting: {msg}")
                last_error = msg

    threading.Thread(target=loop, name="inbox-watcher", daemon=True).start()
    return stop
