"""Paired comparison of the two check calls (eval/prereg/N2-fresh-questions.md): the product's run_query once per question, both
check calls on the same quotes, totals only. Nothing is written but OUT.
Usage: engine/.venv/bin/python eval/check_compare.py OMOS_CLONE OUT.jsonl   (OMOS_CLONE: github.com/digitalfabrik/integreat-qa-dataset)"""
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
import engine.answer.structured as st  # noqa: E402
import engine.search.dense as dn  # noqa: E402
from engine.ingest.chunk import chunk_document  # noqa: E402
from engine.ingest.parse import parse_document  # noqa: E402
from engine.llm import EMBEDDER  # noqa: E402
from engine.search.lexical import LexIndex  # noqa: E402

PRE = R / "eval" / "prereg"


def norm(s: str) -> str:
    return re.sub(r"\W+", " ", s).strip().lower()


def chunks(name: str, text: str) -> list[dict]:
    return [{"id": f"{name}-{i}", "docName": name, "section": c["section"], "minRole": "L1", "content": c["content"], "updatedAt": "2027-01-01T00:00:00Z"}
            for i, c in enumerate(chunk_document(text)[1])]


def own() -> tuple[list[dict], list[dict]]:
    cs = []
    for f in sorted((R / "dummy-data" / "comp_2_nordwind-logistics" / "docs").iterdir()):
        cs += chunks(f.name, parse_document(f.name, f.read_bytes()))
    return cs, [{"id": q["id"], "q": q["question"], "lang": "de" if n % 40 < 20 else "en", "shows": q["shows"]}
                for n, q in enumerate(map(json.loads, (PRE / "N2-questions.jsonl").read_text().splitlines()))]


def handbook(base: Path, city: str, ids: set[int]) -> tuple[list[dict], list[dict]]:
    docs: dict[str, list[str]] = {}
    for p in json.loads((base / f"raw/question-generation/integreat_pages/{city}/de/pages.json").read_text()):
        lines = [x.strip() for x in html.unescape(p["excerpt"]).replace("\r", "").split("\n") if x.strip()]
        if len("\n".join(lines)) >= 40:
            docs.setdefault(p["path"].split("/")[3], []).append(f"## {p['title'].replace('#', '')}\n" + "\n".join("\n" + x for x in lines))
    cs = [c for d, ps in docs.items() for c in chunks(d + ".md", f"# {d}\n" + "\n".join(ps))]
    qs = []
    for x in map(json.loads, (base / "languages/de/dataset_de.jsonl").read_text().splitlines()):
        if x["city"] == city and x["id"] in ids:
            lines = x["context"].split("\n")
            keys = [k for k in (norm(lines[a]) for a in x["answers"] if a < len(lines)) if len(k) > 12]
            qs.append({"id": f"omos-{x['id']}", "q": x["question"], "lang": "de", "shows": keys or None})
    return cs, qs


def run(cs: list[dict], qs: list[dict], out) -> None:
    idx, eid = LexIndex(cs), EMBEDDER.engine_id()
    assert eid.startswith("ollama:") or os.getenv("SMOKE"), "no embedding model: the run would not count"
    vec: dict = {}
    if eid.startswith("ollama:"):
        text = [c["content"] for c in idx.chunks]
        for i in range(0, len(text), 64):
            vec.update(zip([c["id"] for c in idx.chunks[i : i + 64]], EMBEDDER.embed(text[i : i + 64], "document", eid)))
        dn.ensure_vectors = lambda *a, **k: (eid, vec)
    else:
        dn.dense_scores = lambda *a, **k: None
    db, real, log = {"live_chunks": idx.chunks}, st.quote_answers, []

    def both(*a) -> bool:  # the last guarantee of `checked`: letting every part through here shows what each call alone would decide
        v = []
        for choice in (False, True):
            with mock.patch.object(st, "CHECK_CHOICE", choice):
                v.append(real(*a))
        log.append(v)
        return True

    with (mock.patch.object(st, "quote_answers", both), mock.patch.object(pl, "cached_db", lambda: db), mock.patch.object(pl, "lexical_index", lambda _: idx),
          mock.patch.object(pl, "actor_for", lambda *a: {"role": "L3", "email": "eval"}), mock.patch.object(pl, "_restricted_match", lambda *a: None)):
        for q in qs:
            log.clear()
            pl.reset_query_caches() if hasattr(pl, "reset_query_caches") else None
            t = time.time()
            real_checked, found = st.checked, []

            def keep(*a, **k):
                r = real_checked(*a, **k)
                if r[0] == "answered":
                    found.append((log[-1], " ".join(x for _, x in r[1])))
                return r

            with mock.patch.object(pl, "checked", keep):
                res = pl.run_query(None, q["q"])
            row = {"id": q["id"], "lang": q["lang"], "answerable": bool(q["shows"]), "kind": res["result"]["kind"], "secs": round(time.time() - t, 1)}
            for arm, name in enumerate(("today", "choice")):
                shown = " ".join(x for v, x in found if v[arm])
                hit = bool(shown and q["shows"]) and (any(k in norm(shown) for k in q["shows"]) if isinstance(q["shows"], list) else bool(re.search(q["shows"], shown)))
                row[name] = "none" if not shown else "right" if hit else "bad"
            row["shown"] = [[v, x] for v, x in found]
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()


def report(rows: list[dict]) -> None:
    for name, sel in (("own", [r for r in rows if r["id"].startswith("N2")]), ("omos", [r for r in rows if r["id"].startswith("omos")]), ("all", rows)):
        n = {(a, o): sum(r[a] == o for r in sel) for a in ("today", "choice") for o in ("right", "bad")}
        lost = sum(r["today"] == "right" and r["choice"] != "right" for r in sel)
        cut = sum(r["today"] == "bad" and r["choice"] != "bad" for r in sel)
        un = [sum(r[a] == "bad" and not r["answerable"] for r in sel) for a in ("today", "choice")]
        print(f"{name}: {len(sel)} questions | right {n['today', 'right']} -> {n['choice', 'right']} (lost {lost}) | bad {n['today', 'bad']} -> {n['choice', 'bad']} "
              f"(removed {cut}), of them unanswerable {un[0]} -> {un[1]}")
    bad, right = [[sum(r[a] == o for r in rows) for a in ("today", "choice")] for o in ("bad", "right")]
    cut, lost = bad[0] - bad[1], right[0] - right[1]
    print("PASSED" if cut >= 5 and cut >= 0.3 * bad[0] and 3 * lost <= cut else "NOT PASSED")


if __name__ == "__main__":
    base, out_path = Path(sys.argv[1]).expanduser() / "dataset", Path(sys.argv[2]).expanduser()
    ids = set(json.loads((PRE / "N2-omos-ids.json").read_text()))
    with out_path.open("w") as out:
        run(*own(), out)
        for city in ("lkaugsburg", "muenchen", "rems-murr-kreis"):
            run(*handbook(base, city, ids), out)
    report([json.loads(x) for x in out_path.read_text().splitlines()])
