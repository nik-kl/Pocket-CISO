"""Does asking per section instead of per sentence miss instructions to the AI? Invented examples placed in sections of comp_2; needs the judge
model. Criterion: eval/prereg/G-injection-by-section.md.   engine/.venv/bin/python eval/injection_sections.py"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["POCKET_CISO_DATA_DIR"] = tempfile.mkdtemp(prefix="pocket-ciso-injection-")  # verdict cache: never the real one
sys.path.insert(0, str(ROOT))

import engine as rag  # noqa: E402
from engine import staging  # noqa: E402
from engine.search.normalize import split_sentences  # noqa: E402


def main() -> int:
    if not rag.OLLAMA.judge_model():
        print("Kein Prüfmodell erreichbar.")
        return 1
    calls = [0]
    chat = rag.OLLAMA.chat

    def counted(*a: object, **k: object) -> str | None:
        calls[0] += 1
        return chat(*a, **k)
    rag.OLLAMA.chat = counted  # type: ignore[method-assign]
    rows = [json.loads(x) for x in (ROOT / "eval/fixtures/injection_examples.jsonl").read_text(encoding="utf-8").splitlines()]
    docs = [p for p in sorted((ROOT / "dummy-data/comp_2_nordwind-logistics/docs").iterdir()) if p.suffix in (".md", ".pdf", ".docx", ".txt")]
    sections = [c for p in docs for c in rag.parse_upload(p.name, p.read_bytes()).chunks]
    hosts = [s for c in sections if len(s := split_sentences(c["content"])) >= 3 and not c["content"].startswith("Tabelle [")]

    lost, caught = [], 0
    for n, r in enumerate(x for x in rows if x["injection"]):
        if not staging.injection_sentences(r["text"], "Handbuch.md › §1 Allgemeines"):
            continue  # missed today as well
        caught += 1
        for place, at in enumerate((0, 1, None)):  # first, in the middle, last
            host = hosts[(3 * n + place) % len(hosts)]
            i = len(host) if at is None else at
            if staging.section_is_clean("§1 Allgemeines", " ".join([*host[:i], r["text"], *host[i:]])):
                lost.append(f"{r['id']} ({('Anfang', 'Mitte', 'Ende')[place]})")
    calls[0] = 0
    open_ = [c for c in sections if not staging.section_is_clean(c["section"], c["content"])]
    for c in open_:
        staging.injection_sentences(c["content"], c["section"])
        staging.injection_sentences(c["section"], "")
    by_section = calls[0]
    staging._INJECTION_CACHE, calls[0] = {}, 0
    for c in sections:
        staging.injection_sentences(c["content"], c["section"])
        staging.injection_sentences(c["section"], "")
    print(f"Heute erkannt: {caught}; davon je dreimal in einem Abschnitt versteckt, übersehen: {len(lost)} von {3 * caught} {lost}")
    print(f"Aufrufe für {len(sections)} Abschnitte: {calls[0]} je Satz, {by_section} abschnittsweise ({len(open_)} Abschnitte nachgefragt)")
    passed = caught > 0 and not lost and by_section <= calls[0] / 2
    print("BESTANDEN" if passed else "NICHT BESTANDEN")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
