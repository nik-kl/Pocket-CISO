"""Paired run of the 'who' gate (eval/prereg/W2-who-gate.md): the product's run_query twice per question, switch off and on.
Usage: engine/.venv/bin/python eval/who_compare.py OMOS_CLONE OUT.jsonl   (OMOS_CLONE: github.com/digitalfabrik/integreat-qa-dataset)"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from pathlib import Path
from unittest import mock

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))
os.environ.setdefault("POCKET_CISO_SECRET", "pocket-ciso-eval-secret-0123456789abcdef")
import engine.answer.pipeline as pl  # noqa: E402
import engine.search.dense as dn  # noqa: E402
from engine.ingest.chunk import chunk_document  # noqa: E402
from engine.ingest.parse import parse_document  # noqa: E402
from engine.llm import EMBEDDER, OLLAMA  # noqa: E402
from engine.search.lexical import LexIndex  # noqa: E402

FOLDERS = {"c1": "comp_1_policy-samples", "c2": "comp_2_nordwind-logistics"}


def chunks(name: str, text: str) -> list[dict]:
    return [{"id": f"{name}-{i}", "docName": name, "section": c["section"], "minRole": "L1", "content": c["content"], "updatedAt": "2027-01-01T00:00:00Z"}
            for i, c in enumerate(chunk_document(text)[1])]


def corpus(name: str, base: Path) -> list[dict]:
    if name in FOLDERS:
        return [c for f in sorted((R / "dummy-data" / FOLDERS[name] / "docs").iterdir()) for c in chunks(f.name, parse_document(f.name, f.read_bytes()))]
    docs: dict[str, list[str]] = {}
    for p in json.loads((base / f"dataset/raw/question-generation/integreat_pages/{name}/de/pages.json").read_text()):
        lines = [x.strip() for x in html.unescape(p["excerpt"]).replace("\r", "").split("\n") if x.strip()]
        if len("\n".join(lines)) >= 40:
            docs.setdefault(p["path"].split("/")[3], []).append(f"## {p['title'].replace('#', '')}\n" + "\n".join("\n" + x for x in lines))
    return [c for d, ps in docs.items() for c in chunks(d + ".md", f"# {d}\n" + "\n".join(ps))]


def run(cs: list[dict], qs: list[dict], out) -> None:
    idx, eid, vec = LexIndex(cs), EMBEDDER.engine_id(), {}
    if os.getenv("SMOKE"):
        dn.dense_scores = lambda *a, **k: None
    else:
        assert eid.startswith("ollama:") and OLLAMA.llm_model(), "a model is missing: the run would not count"
        for i in range(0, len(idx.chunks), 64):
            part = idx.chunks[i : i + 64]
            vec.update(zip([c["id"] for c in part], EMBEDDER.embed([c["content"] for c in part], "document", eid)))
        dn.ensure_vectors = lambda *a, **k: (eid, vec)
    db = {"live_chunks": idx.chunks}
    with (mock.patch.object(pl, "cached_db", lambda: db), mock.patch.object(pl, "lexical_index", lambda _: idx),
          mock.patch.object(pl, "actor_for", lambda *a: {"role": "L3", "email": "eval"}), mock.patch.object(pl, "_restricted_match", lambda *a: None)):
        for q in qs:
            row = {"id": q["id"], "question": q["question"], "answerable": bool(q["shows"])}
            for arm in ("off", "on"):
                pl.reset_retrieval_cache()
                t = time.time()
                with mock.patch.object(pl, "WHO_ANY", arm == "on"):
                    res = pl.run_query(None, q["question"])["result"]
                shown = " ".join(s["text"] for s in res["segments"] if s["type"] == "text") if res["kind"] == "answer" else ""
                row[arm] = "none" if not shown else "right" if q["shows"] and re.search(q["shows"], shown) else "bad"
                row[arm + "_shown"], row[arm + "_secs"] = shown, round(time.time() - t, 1)
                row[arm + "_why"] = [p.get("reason") for p in res["trace"].get("parts") or []]
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()


def report(rows: list[dict]) -> None:
    n = {(a, o): sum(r[a] == o for r in rows) for a in ("off", "on") for o in ("right", "bad")}
    un = [sum(r[a] == "bad" and not r["answerable"] for r in rows) for a in ("off", "on")]
    more, worse = n["on", "right"] - n["off", "right"], n["on", "bad"] - n["off", "bad"]
    print(f"{len(rows)} questions | right {n['off', 'right']} -> {n['on', 'right']} | bad {n['off', 'bad']} -> {n['on', 'bad']}, of them unanswerable {un[0]} -> {un[1]}"
          f" | changed {[r['id'] for r in rows if r['off'] != r['on']]}")
    print("PASSED" if more >= 3 and 4 * worse <= more else "NOT PASSED")


if __name__ == "__main__":
    base, out_path = Path(sys.argv[1]).expanduser(), Path(sys.argv[2]).expanduser()
    questions = [json.loads(x) for x in (R / "eval/prereg/W2-questions.jsonl").read_text().splitlines()]
    with out_path.open("w") as out:
        for name in dict.fromkeys(q["corpus"] for q in questions):
            run(corpus(name, base), [q for q in questions if q["corpus"] == name], out)
    report([json.loads(x) for x in out_path.read_text().splitlines()])
