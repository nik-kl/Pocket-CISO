"""Prototype "Bestandsprüfung": does the released corpus document each requirement of a catalogue?

  engine/.venv/bin/python eval/audit_catalog.py CATALOG.jsonl --workdir DIR [--role L3] [--out DIR]

CATALOG.jsonl: one requirement per line, {"id": "BCM-01", "question": "<the requirement as a question, in your own words>"}.
--workdir: an eval workdir with an imported corpus (/tmp/pocket-ciso-rag/work/<company>-ollama, see eval.py).
Each requirement runs as an ordinary query (run_query) in the auditor's role view. Result per requirement:
  belegt           the answer with its verbatim source sentences, document and section
  widersprüchlich  the contradiction rule found differing values: values and sources
  nicht belegt     nothing confirmed; candidate passages (search hits) for a human to check
Writes audit.md and audit.csv to --out. Limits: "belegt" says that a statement exists, not that it is adequate; "nicht belegt"
can be a search miss; contradictions are found for differing numeric values only; a part of the requirement the answer
leaves open is flagged "teilweise".
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval as ev  # noqa: E402  (eval/eval.py: token, result extraction)


def classify(res: dict[str, Any]) -> dict[str, Any]:
    """One run_query result → status and evidence rows (document, section, text)."""
    x = ev.extract(res)
    result = res.get("result") or {}
    if x["contradiction"]:  # the labelled hits carry the differing values as shown to the user ("12 Zeichen")
        ev_rows = [(h["docName"], h["section"], ", ".join(h["values"])) for h in result.get("hits") or [] if h.get("values")]
        return {"status": "widersprüchlich", "answer": "", "evidence": ev_rows}
    if x["kind"] == "answer":
        cites, spans = result.get("citations") or {}, result.get("spans") or {}
        ev_rows = []
        for s in result.get("segments") or []:
            c = cites.get(s.get("chunkId")) if s.get("type") == "cite" else None
            if c:
                ev_rows.append((c["docName"], c["section"], (spans.get(s.get("spanId")) or {}).get("text") or c["content"]))
        return {"status": "belegt" + (" (teilweise)" if x["partial"] else ""), "answer": x["answer"], "evidence": ev_rows}
    return {"status": "nicht belegt", "answer": "", "evidence": [(h.get("docName", ""), h.get("section", ""), h.get("content", "")) for h in result.get("hits") or []]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("catalog")
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--role", default="L3")
    ap.add_argument("--out", default=".")
    args = ap.parse_args()
    os.environ.update({k: v for k, v in ev.base_env(Path(args.workdir), "ollama").items() if k.startswith(("POCKET_", "WATCHED_"))})
    import engine as rag  # configuration is read from the environment at import time

    items = [json.loads(ln) for ln in Path(args.catalog).read_text(encoding="utf-8").splitlines() if ln.strip()]
    rows = []
    for it in items:
        try:
            got = classify(rag.run_query(ev.sign_token(args.role), it["question"]))
        except rag.ApiError as e:
            got = {"status": f"Fehler: {e.code}", "answer": "", "evidence": []}
        rows.append({**it, **got})
        print(f"{it['id']}: {got['status']}", flush=True)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    short = lambda t, n=220: t if len(t) <= n else t[: n - 1] + "…"  # noqa: E731
    md = f"# Bestandsprüfung: {Path(args.catalog).name}\n\nRollensicht {args.role} · {rag.engine_label()} · {len(rows)} Anforderungen\n\n"
    md += "".join(f"- {s}: {sum(r['status'].startswith(s) for r in rows)}\n" for s in ("belegt", "widersprüchlich", "nicht belegt"))
    for r in rows:
        md += f"\n## {r['id']} — {r['status']}\n{r['question']}\n"
        md += f"\nAntwort: {r['answer']}\n" if r["answer"] else ""
        label = "Kandidaten (ungeprüft)" if r["status"] == "nicht belegt" else "Belege"
        md += "".join(f"- {label}: {d} · {s} — {short(t)}\n" for d, s, t in r["evidence"]) or "- keine Fundstelle\n"
    (out / "audit.md").write_text(md, encoding="utf-8")
    with open(out / "audit.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "anforderung", "status", "antwort", "dokument", "abschnitt", "text"])
        for r in rows:
            for d, s, t in r["evidence"] or [("", "", "")]:
                w.writerow([r["id"], r["question"], r["status"], r["answer"], d, s, t])
    print(f"\n{out / 'audit.md'} · {out / 'audit.csv'}")


if __name__ == "__main__":
    main()
