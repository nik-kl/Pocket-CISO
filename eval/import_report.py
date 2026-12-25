#!/usr/bin/env python3
"""Import quality without a language model: compares the raw pages of every document with its sections.

    engine/.venv/bin/python eval/import_report.py DIR [--examples 5]     # DIR holds .pdf/.docx files; Markdown on stdout

Signs of a bad import, per document (raw text = plain pypdf extraction, independent of the engine's parser):
- running lines: lines that stand on ≥ 3 and ≥ half of the pages (digits unified) and occur in the sections more than once
- TOC headings: section titles that end in a page number
- hyphens: a word split at a raw line end ("Umset-" / "zung") whose hyphen is still in the sections
- no sentence: sections without a sentence or table statement
- lost words / lost lines: raw words found in no section; raw lines (≥ 4 words) whose words stand together in no two neighbouring sections
Examples quote the documents: never commit the output for foreign documents.
"""
from __future__ import annotations

import argparse
import io
import logging
import re
import sys
import unicodedata
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
logging.getLogger("pypdf").setLevel(logging.CRITICAL)

from engine.ingest.chunk import chunk_document  # noqa: E402
from engine.ingest.parse import parse_document  # noqa: E402

WORD = re.compile(r"[^\W_]{4,}")


def raw_pages(name: str, data: bytes) -> list[list[str]]:
    if name.lower().endswith(".pdf"):
        from pypdf import PdfReader

        texts = [p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages]
    else:
        from docx import Document

        texts = ["\n".join("".join(t.text or "" for t in p.iter() if t.tag.endswith("}t")) for p in Document(io.BytesIO(data)).element.body.iter() if p.tag.endswith("}p"))]
    return [[ln.strip() for ln in unicodedata.normalize("NFKC", t).splitlines() if ln.strip()] for t in texts]


def squeeze(text: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"[\s\-\u00ad|]+", "", text)).casefold()


def running_lines(pages: list[list[str]]) -> set[str]:
    seen = Counter(k for p in pages for k in {squeeze(ln) for ln in p})
    return {k for k, n in seen.items() if n >= 3 and n >= len(pages) / 2 and sum(c.isalpha() for c in k) >= 3}


def signs(pages: list[list[str]], chunks: list[dict[str, str]]) -> dict[str, list[str]]:
    """Sign → findings (each one an example)."""
    bodies = [f"{c['section']} {c['content']}" for c in chunks]
    text = "\n".join(bodies)
    flat, running = squeeze(text), running_lines(pages)
    lines = [ln for p in pages for ln in p]
    words = [set(WORD.findall(squeeze_words(b))) for b in bodies]
    known = set().union(*words) if words else set()
    near = [a | b for a, b in zip(words, words[1:] + [set()])]  # a line may run over the end of a section
    raw = "".join(ln[:-1] if re.search(r"[^\W\d_]-$", ln) else ln + " " for ln in lines)
    out: dict[str, list[str]] = {
        "running lines": [k for k in sorted(running) for _ in range(max(0, flat.count(k) - 1))],
        "TOC headings": [c["section"] for c in chunks if re.search(r"(?:\s|\.{2,})\d{1,3}$", c["section"])],
        "hyphens": [],
        "no sentence": [f"{c['section']}: {c['content'][:80]}" for c in chunks
                        if not re.search(r"(?:[^\W_]+\W+){3,}[^\W_]+[^\n]{0,3}[.!?:;](?:\s|$)|^Tabelle \[|\sTabelle \[", c["content"])],
        "lost words": sorted({w for w in WORD.findall(squeeze_words(raw)) if w not in known}),
        "lost lines": [],
    }
    for a, b in zip(lines, lines[1:]):
        m, n = re.search(r"([^\W\d_]{2,})-$", a), re.match(r"([a-zäöüß]{2,})", b)
        if m and n and n.group(1) not in ("und", "oder", "bzw", "and", "or") and f"{m.group(1)}-{n.group(1)}" in text:
            out["hyphens"].append(f"{m.group(1)}-{n.group(1)}")
    for ln in lines:
        w = set(WORD.findall(squeeze_words(re.sub(r"\S+-$", "", ln))))
        if len(w) >= 4 and squeeze(ln) not in running and squeeze(ln) not in flat and not any(w <= have for have in near):
            out["lost lines"].append(ln)
    return out


def squeeze_words(text: str) -> str:
    return re.sub(r"(?<=[^\W\d_])[-\u00ad](?=[^\W\d_])", "", text).casefold()


def one(path: str) -> dict[str, Any]:
    p = Path(path)
    data = p.read_bytes()
    pages = raw_pages(p.name, data)
    _, chunks = chunk_document(parse_document(p.name, data))
    return {"name": p.name, "pages": len(pages), "sections": len(chunks), "signs": signs(pages, chunks)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir", type=Path)
    ap.add_argument("--examples", type=int, default=5)
    args = ap.parse_args(argv)
    files = sorted((f for f in args.dir.iterdir() if f.suffix.lower() in (".pdf", ".docx")), key=lambda f: -f.stat().st_size)
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows = sorted(pool.map(one, map(str, files)), key=lambda r: r["name"])
    keys = list(rows[0]["signs"]) if rows else []
    print("| document | pages | sections | " + " | ".join(keys) + " |\n|" + "---|" * (len(keys) + 3))
    for r in rows:
        print(f"| {r['name']} | {r['pages']} | {r['sections']} | " + " | ".join(str(len(r["signs"][k])) for k in keys) + " |")
    print("| **sum** | " + " | ".join(str(sum(v)) for v in zip(*([r["pages"], r["sections"], *(len(r["signs"][k]) for k in keys)] for r in rows))) + " |")
    for r in rows:
        print(f"\n## {r['name']}")
        for k in keys:
            for text, n in Counter(r["signs"][k]).most_common(args.examples):
                print(f"- {k}{f' ×{n}' if n > 1 else ''}: {text[:160]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
