"""Versions that are no longer in force. Before an approval replaces a document, its sections go verbatim to
data/history/<sha256 of the file>.json; the audit entry names that hash, so a changed or missing file shows.
Reading and withdrawing is the gateway's part (src/lib/db/history.ts); only L3 reads old versions."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .config import DATA_DIR, now_iso
from .store import _atomic_write

HISTORY_DIR = DATA_DIR / "history"
RECORDED = re.compile(r"; alte Fassung ([0-9a-f]{64}(?:, [0-9a-f]{64})*)(?:; Bestand [0-9a-f]{64})?$")  # at the end, after any free text; same in src/lib/db/history.ts


def archive(live: list[dict[str, Any]], names: set[str | None], actor: str, replaced_by: str) -> str:
    """Call before the merge changes `live`. Returns the note for the audit entry ("" when nothing was in force)."""
    ids = []
    for name in sorted(n for n in names if n):
        chunks = [{k: v for k, v in c.items() if k not in ("facts", "factsVersion")} for c in live if c["docName"] == name]
        if not chunks:
            continue
        payload = json.dumps({"v": 1, "docName": name, "endedAt": now_iso(), "endedBy": actor, "cause": "replaced", "replacedBy": replaced_by, "chunks": chunks}, ensure_ascii=False, indent=2)
        payload = payload.encode("utf-8", "backslashreplace").decode("utf-8")  # a lone surrogate must not block the approval
        ids.append(hashlib.sha256(payload.encode("utf-8")).hexdigest())
        HISTORY_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        _atomic_write(HISTORY_DIR / f"{ids[-1]}.json", payload)
    return f"; alte Fassung {', '.join(ids)}" if ids else ""


def withdrawn(audit_logs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(name, highest reading role) of every document ever withdrawn, from the audit log (written by src/lib/db/history.ts)."""
    found = ((e["target"], re.match(r"\d+ Abschnitt\(e\) bis (L[123]) außer Kraft;", e["detail"])) for e in audit_logs if e["action"] == "DOCUMENT_WITHDRAWN")
    return [(name, m[1]) for name, m in found if m]


def problem(audit_logs: list[dict[str, Any]]) -> str:
    """First recorded version that is missing or changed, "" when all are as written."""
    for e in audit_logs:
        m = RECORDED.search(e["detail"]) if e["action"] in ("APPROVED_AND_MERGED", "DOCUMENT_WITHDRAWN") else None
        for i in m[1].split(", ") if m else []:
            try:
                if hashlib.sha256((HISTORY_DIR / f"{i}.json").read_bytes()).hexdigest() != i:
                    return f"Alte Fassung zu {e['id']} wurde verändert"
            except OSError:
                return f"Alte Fassung zu {e['id']} fehlt"
    return ""
