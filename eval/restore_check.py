#!/usr/bin/env python3
"""Restore check: is the data dir in POCKET_CISO_DATA_DIR a usable, untampered state? Exits 0 with "BESTANDEN" or 1 with the
first reason. Checks: database parses, audit chain (every entry's hash and link), head anchor (needs the same
POCKET_CISO_SECRET as the system the backup came from), content hash of every live chunk, vectors file parses (its numbers are not
verifiable here: check the archive checksum before unpacking), and —
with a question as argument — stage 1 returns search hits for it (no LLM, role L1).

    POCKET_CISO_DATA_DIR=/pfad/zur/kopie POCKET_CISO_SECRET=… engine/.venv/bin/python eval/restore_check.py ["Frage"]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine as rag  # noqa: E402
from engine import history  # noqa: E402
from engine.config import VEC_PATH, ApiError, sha256  # noqa: E402
from engine.store import GENESIS, audit_anchor, live_hash, recorded_live_hash  # noqa: E402


def problem(question: str = "") -> str:
    """First problem found, "" when the state is good."""
    try:
        return _problem(question)
    except (KeyError, TypeError) as e:  # valid JSON without the expected fields
        return f"Datenbank unvollständig: {type(e).__name__} {e}"


def _problem(question: str) -> str:
    try:
        db = rag.read_db()
    except ApiError as e:
        return f"Datenbank: {e.code}"
    prev = GENESIS
    for e in db["audit_logs"]:
        fields = [e["prevHash"], e["id"], e["timestamp"], e["actor"], e["role"], e["action"], e["target"], e["status"], e["detail"]]
        text = json.dumps(fields, ensure_ascii=False, separators=(",", ":")) if e.get("v") == 2 else "|".join(fields)
        if e["prevHash"] != prev or e["hash"] != sha256(text):
            return f"Audit-Kette gebrochen bei {e['id']}"
        prev = e["hash"]
    if db["meta"].get("auditAnchor") != audit_anchor(len(db["audit_logs"]), prev):
        return "Audit-Anker passt nicht zum Kettenkopf (Ende abgeschnitten, anderes Secret oder Datenbank ohne Anker)"
    bad = [c["id"] for c in db["live_chunks"] if c["sha256"] != sha256(f"{c['docName']}|{c['section']}|{c['content']}")]
    if bad:
        return f"{len(bad)} Abschnitt(e) mit falschem Inhalts-Hash, erster: {bad[0]}"
    recorded = recorded_live_hash(db)  # absent before the first start of a version that records it
    if recorded and recorded != live_hash(db["live_chunks"]):
        return "Richtlinientexte weichen vom Stand im Audit-Log ab"
    old = history.problem(db["audit_logs"])
    if old:
        return old
    if VEC_PATH.exists():
        try:
            json.loads(VEC_PATH.read_text(encoding="utf-8"))
        except ValueError:
            return "vectors.json ist beschädigt (löschen: wird beim nächsten Start neu berechnet)"
    if question and not rag.run_fast(None, question)["fast"]["hits"]:
        return "Die Frage liefert keine Fundstelle"
    print(f"{len(db['audit_logs'])} Audit-Einträge, {len(db['live_chunks'])} Abschnitte, {len(db['staged_diffs'])} Diffs")
    return ""


if __name__ == "__main__":
    why = problem(" ".join(sys.argv[1:]))
    print("NICHT BESTANDEN: " + why if why else "BESTANDEN")
    sys.exit(1 if why else 0)
