#!/usr/bin/env python3
"""Lint: 3-word sequences of question files that also occur in the engine code, the glossary or the prompts — a sign that
a rule, a glossary entry or a prompt was fitted to the questions.

    engine/.venv/bin/python eval/lint_questions.py QUESTIONS.jsonl [MORE.jsonl ...] [--in PATH ...]   # default --in engine/

Question files: one JSON object per line with a "question" field (any other line counts as plain text). Searched: every
.py/.json/.md/.txt/.ts/.tsx file under the --in paths (engine/ holds the code, glossary.json and all prompts). Prints each
shared sequence with the number of questions containing it and the files it occurs in — never the question text — and
exits with 1 when there is one.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUFFIXES = {".py", ".json", ".md", ".txt", ".ts", ".tsx"}
SKIP = {".venv", "__pycache__", "node_modules"}


def trigrams(text: str) -> set[str]:
    words = re.findall(r"\w+", text.casefold())
    return {" ".join(words[i : i + 3]) for i in range(len(words) - 2)}


def questions(path: Path) -> list[str]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(str(json.loads(line)["question"]))
            except (ValueError, KeyError, TypeError):
                out.append(line)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("questions", nargs="+", type=Path, help="question files (jsonl)")
    ap.add_argument("--in", dest="where", nargs="+", type=Path, default=[ROOT / "engine"], help="files or folders to search (default: engine/)")
    args = ap.parse_args(argv)
    files = [f for p in args.where for f in ([p] if p.is_file() else sorted(p.rglob("*")))
             if f.is_file() and f.suffix in SUFFIXES and not SKIP & set(f.parts)]
    code = {f: trigrams(f.read_text(encoding="utf-8", errors="ignore")) for f in files}
    asked = [trigrams(q) for p in args.questions for q in questions(p)]
    found = 0
    for seq in sorted(set().union(*asked)):
        where = [f.name for f, grams in code.items() if seq in grams]
        if where:
            found += 1
            print(f"{seq!r}: {sum(seq in a for a in asked)} question(s) · {', '.join(where)}")
    print(f"{found} shared 3-word sequence(s) · {len(asked)} question(s) · {len(files)} file(s) searched")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
