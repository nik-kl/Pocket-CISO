"""Page furniture out of the text before it is split into sections: running headers and footers, tables of contents,
line-end hyphens. Rules of layout and typography only, never of content; what is removed stands elsewhere in the document."""
from __future__ import annotations

import functools
import itertools
import re
from bisect import bisect_left
from collections import Counter

from .parse import CELL_BREAK, MAX_PDF_PAGES, PAGE_FOOTER

TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
TABLE_SEP = re.compile(r"^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$")
LINE = 300  # a printed line is shorter; longer ones are no entry of a table of contents
EDGE = 12  # lines at the top and bottom of a page that can belong to a running header or footer
TOC_LINE = re.compile(r"^(?P<title>.*?[^\W\d_].*?)(?:\s*(?:\.\s?){2,}\s*|\s+)(?P<page>\d{1,3})\s*$")
TOC_TITLE = re.compile(r"^#*\s*(?:inhalt|inhaltsverzeichnis|inhaltsübersicht|(?:table of )?contents)\s*:?$", re.I)
WORD = r"(?<![^\W\d_])[^\W\d_]+"  # from its first letter on: a search that may start inside a word takes quadratic time
SPLIT_WORD = re.compile(rf"({WORD})-$")
SECTION_MARK = re.compile(r"^\s*(?:§|(?:abschnitt|anhang|anlage|artikel|kapitel|teil|annex|appendix|article|chapter|part|schedule|section)\b)", re.I)
PAGE_PLACE = re.compile(r"^\W*(\d+)\b|\b(?:Seite|Page|S\.|p\.)\s*(\d+)|(\d+)(?:\s*(?:[/|]|von|of)\s*(\d+))?\W*$", re.I)  # first, last, "Seite 3", "3 / 9"
AND_OR = {"und", "oder", "bzw", "sowie", "and", "or"}  # "Informations- und …": a suspended hyphen stays


def _key(line: str) -> str:
    """Same line on the next page, whatever its page number and its side (left/right pages); "Anlage 1" / "Anlage 2" are headings and stay different."""
    line = re.sub(r"\s+", " ", line).strip().casefold()
    return line if SECTION_MARK.match(line) else re.sub(r"^#\s|\s#$", "", re.sub(r"\d+", "#", line))


@functools.lru_cache(maxsize=4096)
def _numbers(line: str) -> Counter[int]:
    return Counter(int(n) for n in re.findall(r"\d{1,18}", line))


@functools.lru_cache(maxsize=4096)
def _places(line: str) -> set[int]:
    return {int(n) for m in PAGE_PLACE.finditer(line) for n in m.groups() if n and len(n) <= 18}


def _same(a: str, b: str, pages: int) -> bool:
    """Two lines with the same key, `pages` apart: all numbers equal, or the only one that differs counts the pages and stands
    where a page number does. Any other number is content ("aufbewahren: 10 Jahre" / "aufbewahren: 6 Jahre")."""
    x, y = _numbers(a), _numbers(b)
    if x == y:
        return True
    old, new = sorted((x - y).elements()), sorted((y - x).elements())
    return len(old) == len(new) and {m - n for n, m in zip(old, new)} == {pages} and len(set(new)) == 1 and set(new) <= _places(b)


def _head(line: str) -> str:
    """Fixed part of a header that also names the chapter: "Leitlinie – Kapitel 3" → "leitlinie –"."""
    m = re.match(r"([^|]{8,}?\s[–—|-]\s)\S", line.strip())
    return _key(m.group(1)) if m and not TABLE_ROW.match(line) else ""


def _edges(page: list[str]) -> list[str]:
    lines = [ln for ln in page if ln.strip()]
    return lines if len(lines) <= 2 * EDGE else lines[:EDGE] + lines[-EDGE:]


def _tables(page: list[str]) -> list[list[int]]:
    """Line numbers of each block of table rows. A label row goes only when its whole table is page furniture."""
    return [list(g) for is_row, g in itertools.groupby(range(len(page)), key=lambda i: bool(TABLE_ROW.match(page[i]))) if is_row]


def _drop_running_lines(pages: list[list[str]]) -> tuple[list[list[str]], int]:
    """A line at a page edge that is the same (page number aside) on ≥ 3 and ≥ half of the pages stays only where it first
    occurs, so version, date and release survive once; a bare page number stays nowhere."""
    if len(pages) > MAX_PDF_PAGES:  # only a text file can have more; the comparison of all pages would take too long
        return pages, 0
    limit = max(3, len(pages) / 2)
    full = Counter(k for p in pages for k in {_key(ln) for ln in _edges(p)})
    heads = Counter(k for p in pages for k in {_head(ln) for ln in [x for x in p if x.strip()][:1] + [x for x in p if x.strip()][-1:]} if k)
    where: dict[str, list[tuple[int, str, int]]] = {}  # key → page, line and sum of its numbers for every occurrence at a page edge
    for n, p in enumerate(pages):
        for ln in _edges(p):
            where.setdefault(_key(ln), []).append((n, ln, sum(_numbers(ln).elements())))
    seen: set[str] = set()
    removed = 0

    def running(line: str) -> bool:
        return full[_key(line)] >= limit or heads[_head(line)] >= limit

    def same_on(n: int, line: str) -> set[int]:
        """Other pages (the first two) whose edge has the same line, a page number aside."""
        same: set[int] = set()
        total, most = sum(_numbers(line).elements()), _numbers(line).total()
        for m, ln, s in where.get(_key(line), ()):
            # sums first, a quick no for most pairs of a long document: each differing number is n - m higher
            if m != n and (s == total or 1 <= (total - s) / (n - m) <= most) and _same(ln, line, n - m):
                same.add(m)
                if len(same) == 2:
                    break
        return same

    out = []
    for n, page in enumerate(pages):
        page = list(page)
        here: set[str] = set()
        labels = {i for t in _tables(page) if any(TABLE_SEP.match(page[i]) for i in t[1:2]) and any(len(same_on(n, page[i])) < 2 for i in t[2:]) for i in t[:2]}
        for step in (1, -1):  # from the top edge inwards, then from the bottom edge
            idx = range(len(page)) if step == 1 else range(len(page) - 1, -1, -1)
            for i in idx:
                if not page[i].strip():
                    continue
                if i in labels or not running(page[i]):
                    break
                key = _key(page[i])
                bare = sum(c.isalpha() for c in key) < 4 and "§" not in key
                same = same_on(n, page[i])
                equal = any(_same(ln, page[i], 0) for m, ln, s in where.get(key, ()) if m != n and s == sum(_numbers(page[i]).elements()))
                if bare and equal and _numbers(page[i]) and re.search(r"[^\W\d_]|%", page[i]):
                    break  # "24 h" at the end of several pages is a value, a page number changes
                # equal, or counting on ≥ 3 pages: two numbers can rise by chance
                again = len(same) >= 2 or any(_same(ln, page[i], 0) for m, ln, s in where.get(key, ()) if m < n and s == sum(_numbers(page[i]).elements()))
                if again and (bare or (key in seen and min(same) < n)):
                    page[i] = ""
                    removed += 1
                else:
                    here.add(key)
        seen |= here
        out.append(page)
    return out, removed


def _squeeze(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _entry(line: str) -> re.Match[str] | None:
    """Line of a table of contents, also as a table row; long leaders ("........") aside."""
    text = " ".join(line.strip().strip("|").split("|")) if TABLE_ROW.match(line) else line
    text = text if len(text) <= LINE else re.sub(r"[.\s]{4,}", " ", text)
    return TOC_LINE.match(text) if len(text) <= LINE else None


class _Later:
    """Where a title stands after a line of the document: anywhere, or as one or more whole lines, a section number aside."""

    def __init__(self, lines: list[str], on_page: list[int]) -> None:
        bare = lambda t: _squeeze(re.sub(r"^\W*(?:\d+(?:\.\d+){0,9}\.?\s)?", "", t))  # noqa: E731
        self.starts: dict[int, int] = {}  # place in the text → page
        self.stops: set[int] = set()
        self.after: list[int] = []  # line → place in the text behind it
        self.whole: dict[str, list[int]] = {}
        parts, at = [], 0
        for k, ln in enumerate(lines):
            if whole := _squeeze(ln):
                self.starts[at] = self.starts[at + len(whole) - len(bare(ln))] = on_page[k]
                parts.append(whole)
                at += len(whole)
                self.stops.add(at)
            self.after.append(at)
        self.text = "".join(parts)

    def places(self, want: str, line: int) -> list[int]:
        """shortcut: the first 50 places; a title repeated more often is no title of a table of contents."""
        if want not in self.whole:
            found, at = [], self.text.find(want)
            while at >= 0:
                if at in self.starts and at + len(want) in self.stops:
                    found.append(at)
                at = self.text.find(want, at + 1)
            self.whole[want] = found
        found = self.whole[want]
        n = bisect_left(found, self.after[line])
        return found[n : n + 50]


def _is_toc(lines: list[str], paged: bool, end: int, block: list[tuple[int, str]], later: _Later) -> bool:
    """Half of the titles stand after `end` as one or more whole lines, a section number aside; with pages: at the distance
    from the printed page number that most of them share (a cover shifts all alike). Else it is a list of values."""
    shifts: dict[int, set[int]] = {}
    for n, title in block:
        page = _entry(lines[n])
        want = _squeeze(title)
        for at in later.places(want, end) if want else ():
            shifts.setdefault(later.starts[at] - int(page["page"]) if page and paged else 0, set()).add(n)
    best = max(shifts, key=lambda s: len(shifts[s]), default=0)
    return len(set().union(*(shifts.get(best + d, set()) for d in (-1, 0, 1)))) >= len(block) / 2


def _drop_toc(lines: list[str]) -> tuple[list[str], int]:
    """Block of ≥ 3 lines "title … page number" with rising page numbers: each line goes whose title comes again later. One
    line without a number inside the block is the first half of a wrapped title."""
    out = list(lines)
    on_page = list(itertools.accumulate(ln == "\f" for ln in lines))
    later: _Later | None = None  # only a document with a possible table of contents needs it
    removed = i = 0
    while i < len(lines):
        if not re.search(r"\w", lines[i]):
            i += 1
            continue
        block: list[tuple[int, str]] = []  # line number, title
        page, count, wrapped, j = 0, 0, None, i
        while j < len(lines):
            m = _entry(lines[j])
            if m and int(m["page"]) >= page:
                if wrapped is not None:
                    block.append((wrapped, lines[wrapped]))
                block.append((j, m["title"]))
                page, count, wrapped = int(m["page"]), count + 1, None
            elif re.search(r"\w", lines[j]):
                if wrapped is not None or not block:
                    break
                wrapped = j
            j += 1
        if count < 3:
            i += 1
            continue
        end = block[-1][0]
        later = later or _Later(lines, on_page)
        gone = [n for n, title in block if _squeeze(title) and later.text.find(_squeeze(title), later.after[end]) >= 0]
        above = next((n for n in range(i - 1, -1, -1) if lines[n].strip()), None)
        named = above is not None and bool(TOC_TITLE.match(lines[above].strip()))
        # without pages nothing tells a page number from a value: then its title or its leaders ("....") must
        sure = on_page[-1] > 0 or named or sum(bool(re.search(r"(?:\.\s?){3,}", lines[n])) for n, _ in block) >= len(block) / 2
        if sure and len(gone) >= len(block) / 2 and _is_toc(lines, on_page[-1] > 0, end, block, later):
            if named:
                gone.append(above)
            for n in gone:
                out[n] = ""
            for n in range(i, end + 1):  # separator rows of a table of contents set as a table
                if TABLE_ROW.match(out[n]) and not re.search(r"\w", out[n]):
                    out[n] = ""
            removed += len(gone)
        i = end + 1
    return out, removed


def _join_split_words(lines: list[str]) -> list[str]:
    """"Umset-" + "zung" → "Umsetzung" when the next line goes on in lower case. A form that also stands inside a line of the
    document decides ("client-side" or "clientside"); otherwise German joins and English keeps the hyphen, because
    English office documents break at real hyphens."""
    text = re.sub(rf"{WORD}-{CELL_BREAK}[^\W\d_]+", "", " ".join(re.sub(rf"{WORD}-\s*$", "", ln) for ln in lines)).casefold()
    known = set(re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", text))
    plain = Counter(re.findall(r"[^\W\d_]+", text))
    german = sum(plain[w] for w in ("der", "die", "und", "ist", "von")) >= sum(plain[w] for w in ("the", "of", "and", "is", "to"))

    def keep(a: str, b: str) -> bool:
        a, b = a.casefold(), b.casefold()
        joined, hyphened = a + b in plain, f"{a}-{b}" in known
        return b in AND_OR or (hyphened if joined != hyphened else (not german or len(a) == 1))

    def in_cell(m: re.Match[str]) -> str:
        space = " " if m[2] in AND_OR else ""  # "Informations- und …"
        return f"{m[1]}-{space}{m[2]}" if keep(m[1], m[2]) else m[1] + m[2]

    cell = re.compile(rf"({WORD})-{CELL_BREAK}([^\W\d_]+)")
    out = [cell.sub(in_cell, cell.sub(in_cell, ln)).replace(CELL_BREAK, "") for ln in lines]  # twice: "in-formationel-len"
    for i, line in enumerate(out):
        m = SPLIT_WORD.search(line.rstrip())
        if not m or TABLE_ROW.match(line):
            continue
        j = next((k for k in range(i + 1, min(i + 2 * EDGE, len(out))) if out[k].strip()), None)  # blank lines: a page break
        if j is None or (j > i + 1 and "\f" not in lines[i + 1:j]):
            continue
        n = re.match(r"\s*([^\W\d_]+)(\S*)\s*", out[j])
        if not n or not n.group(1)[0].islower() or n.group(1) in AND_OR:
            continue
        out[i] = line.rstrip()[: None if keep(m.group(1), n.group(1)) else -1] + n.group(1) + n.group(2)
        out[j] = out[j][n.end():]
    return out


def clean_lines(text: str) -> tuple[list[str], int]:
    """Text (pages separated by form feeds) → lines without page furniture, and how many lines were removed."""
    lines, seen, counted = [], set(), 0
    for ln in text.split("\n"):
        if PAGE_FOOTER.search(ln):  # "Title, Version 2 … Seite 3 von 9": the counter goes, the rest stays once
            rest = PAGE_FOOTER.sub("", ln).strip()
            key = " ".join(rest.casefold().split())
            counted += key in seen or not rest
            ln = "" if key in seen else rest
            seen.add(key)
        lines.append(ln)
    pages: list[list[str]] = [[]]
    for ln in lines:
        if ln.strip(" ") == "\f":
            pages.append([])
        else:
            pages[-1].append(ln)
    pages, running = _drop_running_lines(pages) if len(pages) >= 3 else (pages, 0)
    flat = [ln for n, p in enumerate(pages) for ln in ([""] if n else []) + (["\f"] if n else []) + p]
    flat, toc = _drop_toc(flat)
    return ["" if ln == "\f" else ln for ln in _join_split_words(flat)], counted + running + toc
