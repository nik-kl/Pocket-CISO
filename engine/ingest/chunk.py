"""Semantic chunking: headings (## / §N / 1.2 Title) → atomic chunks ≤ 600 chars; table rows become statements."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, NamedTuple

from ..config import MAX_CHUNK_CHARS
from .clean import TABLE_ROW, clean_lines
from .parse import TextBudget
from ..search.normalize import INVISIBLE, MONTH_ABBREV, MONTHS, UNIT_CANON, fold, split_sentences


MAX_STAGE_CHUNKS = 1000  # per document; more is reported as a conflict, never cut silently

START_CHARS = 600

SQUARE = re.compile(r"(?:(?<=(?<![^\W\d_])m)|(?<=(?<![^\W\d_])[kcdmµ]m))[²³]")  # m², km², m³
RAISED_NUMBER = re.compile(r"(?<![⁰¹²³⁴-⁹⁺⁻⁽])(?=[⁺⁻⁽]?[⁰¹²³⁴-⁹])")
NOTE_BEFORE_UNIT = re.compile(r"(?<![\d.,])(\d{1,9}(?:[.,]\d{1,9})?)(⁽?[⁰¹²³⁴-⁹]{1,3}⁾?)(\s{1,3})(%|€|[^\W\d_]{1,12})(?!\w)")
FRACTION = re.compile(r"(?:(?<![\d.,])(\d{1,4})[ \u00a0\u202f]?)?([¼½¾])")
OTHER_DIGIT = re.compile(r"(?<=\d)(?=[⅐-↉①-⒛₀-₉])")


def _note_after_unit(m: re.Match[str]) -> str:
    """"24¹ Stunden" → "24 Stunden¹": the note must not be read as the value of the unit. 10⁶ and 2⁸ are powers."""
    number, note, space, unit = m.groups()
    if (number in ("2", "10") and note.strip("⁽⁾") != "¹") or not (unit in "%€" or fold(unit) in UNIT_CANON):
        return m[0]
    return f"{number}{space}{unit}{note}"


def _spell_numbers(text: str) -> str:
    """Raised digits, fractions and circled digits as numbers of their own. NFKC alone would join them to the number before them:
    10⁶ → 10^6, 24¹ Stunden → 24 Stunden^1, 1½ → 1,5, while m² → m2 as in questions."""
    text = SQUARE.sub(lambda m: "23"[m[0] == "³"], text)
    text = RAISED_NUMBER.sub("^", NOTE_BEFORE_UNIT.sub(_note_after_unit, text))
    text = FRACTION.sub(lambda m: f"{m[1] or 0},{ {'¼': 25, '½': 5, '¾': 75}[m[2]]}", text)
    return OTHER_DIGIT.sub(" ", text)


class Split(NamedTuple):
    """What staging needs of a document."""
    title: str | None
    chunks: list[dict[str, str]]  # the first MAX_STAGE_CHUNKS
    total: int
    removed: int  # lines of page furniture left out
    start: str  # of the text: the cover may say that it is a draft
    scans: list[int] = []  # PDF pages that are pictures: their text is missing
    struck: list[str] = []  # struck-out text that was left out
    crossed: list[str] = []  # text with a line through it that may be no strike: it was kept
    unread: list[int] = []  # PDF pages with letters the file does not tell: "\ufffd" stands for them
    unsure: list[int] = []  # PDF pages with a table in which some values have no label because it is not clear which one is theirs


# the title is taken whole and trimmed in code: linear on long lines
HEAD_MD = re.compile(r"^\s{0,3}(#{1,6})\s+(.+)$", re.S)
HEAD_PARA = re.compile(r"^\s*§\s*(\d+(?:\.\d+)*[a-z]?)\.?\s+(.+)$", re.S)
# "§ 6 Abs. 1 des …" at the start of a wrapped line is a citation; "§ 2" alone has its title on the next line
PARA_CITE = re.compile(r"^(?:(?:Abs|Absatz|Absätze|Satz|S|Nr|Nrn|Nummer|Buchst|Buchstabe|lit|Ziff|Ziffer|Var|Alt)\b|[a-zäöüß,;)])")
PARA_ONLY = re.compile(r"^\s*§\s*(\d+(?:\.\d+)*[a-z]?)\.?\s*$")
HEAD_NUM = re.compile(r"^\s*(\d+(?:\.\d+){0,9})\.?\s+([A-ZÄÖÜ][^.!?;:]{2,80})\s*$")
# "2 Stunden", "250.000 EUR", "36 Stunden": KPI values in tables/boxes, not numbered headings (their value would leave the chunk text).
QUANTITY_TITLE = re.compile(r"^(stunden?|minuten?|tage[n]?|werktage[n]?|wochen?|monate[n]?|jahre[n]?|sekunden?|prozent|zeichen|versuche[n]?|mal|eur|euro|mb|gb|tb)\b", re.I)


def is_quantity_heading(number: str, title: str) -> bool:
    return bool(re.fullmatch(r"\d{1,3}(\.\d{3})+", number)) or bool(QUANTITY_TITLE.match(title.strip()))


NUM_TITLE = re.compile(r"^§?\s*(\d+(?:\.\d+)*(?:[a-z](?![\w.]))?)\.?\s*[:–-]?\s*(.*)$")  # "§ 3a": a section added between § 3 and § 4
BULLET = re.compile(r"^\s*(?:[-*•◦▪■●○‣➢➔\uf000-\uf0ff]|[xo](?=\s)|\d+[.)])\s+")  # U+F0xx: symbol-font bullets of Word PDFs
MONTH_TITLE = re.compile("^" + MONTHS + r"(?:\s+\d{4}\b|$)")  # "04. April 2019" is a date, not section 4
# "04. April 2019", "4. Okt.", "31. 12. 2026" at the start of a line: the number is the day, not the mark of a list item
DATE_START = re.compile(r"^\s*(?:0?[1-9]|[12]\d|3[01])\.\s+(?:" + MONTHS + r"(?!-)|(?:" + "|".join(m.capitalize() for m in MONTH_ABBREV)
                        + r")\b|(?:0?[1-9]|1[0-2])\.(?:\s*(?:\d{4}|\d{2})\b|\s*$|\s+[^\W\d]))")
ORDINAL_LABEL = re.compile(r"^\s*\d+\.\s+[^\W\d_]+:")  # "2. Schritt: …": without its number the label says less


ITEM_NO = re.compile(r"^\s*(\d{1,9})[.)]\s+(.*)")


def _wrapped_number(before: str, line: str, last: int | None) -> bool:
    """A line that starts like a list item but goes on with the sentence before it: "am" + "31. Dezember", "im" + "3. Quartal",
    "höchstens 3" + "x pro Tag". Its number is content. shortcut: "im" + "3. Quartal" right after an item 2 still counts as item 3."""
    if not before or before[-1] in ".!?:;":
        return False
    m = ITEM_NO.match(line)
    if not m:
        return line.lstrip()[0] in "xo" and before[-1].isdigit()
    return bool(MONTH_TITLE.match(m[2])) or int(m[1]) not in (1, (last or 0) + 1)


def _md_title(raw: str) -> str:
    """Markdown heading text without its closing "##"."""
    text = raw.strip()
    return text.rstrip("#").rstrip() or text


def _pack(paragraphs: list[str]) -> list[str]:
    pieces: list[str] = []
    for p in paragraphs:
        if len(p) <= MAX_CHUNK_CHARS:
            pieces.append(p)
            continue
        cur = ""
        for s in split_sentences(p) or [p]:
            if cur and len(s) > MAX_CHUNK_CHARS:  # what stands before the long sentence stays before it
                pieces.append(cur)
                cur = ""
            at = 0
            while len(s) - at > MAX_CHUNK_CHARS:  # hard wrap pathological sentences at word boundaries
                cut = s.rfind(" ", at, at + MAX_CHUNK_CHARS)
                cut = cut if cut > at else at + MAX_CHUNK_CHARS  # no space (−1): cut at the limit
                pieces.append(s[at:cut].strip())
                at = cut
                while s[at : at + 1].isspace():
                    at += 1
            s = s[at:]
            if cur and len(cur) + 1 + len(s) > MAX_CHUNK_CHARS:
                pieces.append(cur)
                cur = s
            else:
                cur = f"{cur} {s}".strip()
        if cur:
            pieces.append(cur)
    chunks: list[str] = []
    cur = ""
    for p in pieces:
        if cur and len(cur) + 1 + len(p) > MAX_CHUNK_CHARS:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}".strip()
    if cur:
        chunks.append(cur)
    return chunks


def _body_paragraphs(lines: list[str]) -> list[str]:
    paras: list[str] = []
    buf: list[str] = []
    in_item = False
    number: int | None = None  # of the last numbered item

    def end_item() -> None:  # a list item ends as a sentence, but only after its last wrapped line
        nonlocal in_item
        if in_item and buf[-1] and buf[-1][-1] not in ".!?:;,":
            buf[-1] += "."
        in_item = False

    def flush() -> None:
        end_item()
        if buf:
            parts = buf[:1]
            for nxt in buf[1:]:  # "Endgeräte-" + "Richtlinie" (line-break hyphen) → "Endgeräte-Richtlinie"
                glue = re.search(r"\w-$", parts[-1][-2:]) and nxt[:1].isalnum() and not re.match(r"(?:und|oder|bzw|sowie|and|or)\b", nxt)
                parts.append(nxt if glue else f" {nxt}")
            paras.append("".join(parts))
            buf.clear()

    for ln in lines:
        if not ln.strip():
            flush()
            continue
        if BULLET.match(ln) and not _wrapped_number(buf[-1] if buf else "", ln, number):
            date, no = DATE_START.match(ln), int(m[1]) if (m := ITEM_NO.match(ln)) else None
            if not date or not buf or number is not None and no == number + 1:  # else a date within the text
                end_item()
                in_item, number = True, no
            ln = ln if date or ORDINAL_LABEL.match(ln) else BULLET.sub("", ln)
        buf.append(ln.strip())
    flush()
    return [re.sub(r"\s+", " ", p).strip() for p in paras if p.strip()]


TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _is_separator(row: str) -> bool:
    return bool(TABLE_SEP.match(re.sub(r"\s+", " ", row)))  # linear on long lines


def _split_cells(row: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", row.strip().strip("|"))
    return [c.replace("\\|", "|").replace("**", "").replace("`", "").strip() for c in cells]


def _cell_pair(header: list[str], i: int, cell: str) -> str:
    if i < len(header) and header[i]:
        return f"{header[i]}: {cell}"
    return cell


def _row_parts(pairs: list[str], room: int) -> list[list[str]]:
    """A row too long for one section goes on in the next with its first cell, which says what the row is about."""
    if sum(len(p) + 3 for p in pairs) <= room or len(pairs) < 3 or len(pairs[0]) > room // 2:
        return [pairs] if pairs else []
    parts = [pairs[:2]]
    for p in pairs[2:]:
        if sum(len(x) + 3 for x in parts[-1]) + len(p) > room:
            parts.append([pairs[0]])
        parts[-1].append(p)
    return parts


def _table_statements(rows: list[str], label: str, budget: TextBudget) -> list[str]:
    """Markdown table → one self-contained statement per data row: 'Tabelle [§2 Titel]: Spalte: Wert | Spalte: Wert.'"""
    has_header = len(rows) >= 2 and _is_separator(rows[1])
    header = _split_cells(rows[0]) if has_header else []
    body = rows[2:] if has_header else rows
    out: list[str] = []
    for row in body:
        if _is_separator(row):
            continue
        cells = _split_cells(row)
        if not has_header and len(cells) == 2 and all(cells):  # a form: label and value
            cells = [f"{cells[0].rstrip(':')}: {cells[1]}"]
        pairs = [_cell_pair(header, i, cell) for i, cell in enumerate(cells) if cell]
        for part in _row_parts(pairs, MAX_CHUNK_CHARS - len(label) - 13):
            budget.take(len(label) + sum(map(len, part)))
            out.append(f"Tabelle [{label}]: {' | '.join(part).rstrip('.;')}.")
    return out


def _section_paragraphs(lines: list[str], label: str, budget: TextBudget) -> list[str]:
    """Body lines of one section → paragraphs; table blocks become row statements, in document order."""
    paras: list[str] = []
    text: list[str] = []
    table: list[str] = []

    def flush_text() -> None:
        paras.extend(_body_paragraphs(text))
        text.clear()

    def flush_table() -> None:
        paras.extend(_table_statements(table, label, budget))
        table.clear()

    for ln in lines:
        if TABLE_ROW.match(ln):
            flush_text()
            table.append(ln)
            continue
        flush_table()
        text.append(ln)
    flush_text()
    flush_table()
    return paras


def _list_items(lines: list[str]) -> set[int]:
    """Line numbers of "1. Kontaktdaten" / "2. Patente" directly below each other: a numbered list, not headings without text."""
    nums = [HEAD_NUM.match(ln) for ln in lines]
    out: set[int] = set()
    for i, (a, b) in enumerate(zip(nums, nums[1:])):
        if a and b and "." not in a.group(1) + b.group(1) and int(b.group(1)) == int(a.group(1)) + 1:
            out |= {i, i + 1}
    return out


def _head_para(line: str) -> re.Match[str] | None:
    m = HEAD_PARA.match(line)
    return m if m and not PARA_CITE.match(m.group(2)) else None


def _para_titles(lines: list[str]) -> list[str]:
    """"§ 2" on a line of its own + "Geltungsbereich" → "§ 2 Geltungsbereich"."""
    out = list(lines)
    for i, ln in enumerate(lines):
        j = next((k for k in range(i + 1, min(i + 4, len(lines))) if lines[k].strip()), None) if PARA_ONLY.match(ln) else None
        if j is not None and len(lines[j]) <= 100 and re.match(r"\s*[^\W\d_a-zäöü]", lines[j]) and lines[j].rstrip()[-1] not in ".;:,":
            out[i], out[j] = f"{ln.strip()} {lines[j].strip()}", ""
    return out


def _is_part_of(below: dict[str, Any] | None, sec: dict[str, Any]) -> bool:
    """The next section stands under this one: "4 Zugriff" above "4.1 Kennwörter", or a heading of a deeper level."""
    if below is None:
        return False
    return below["number"].startswith(f"{sec['number']}.") or bool(sec["depth"] and below["depth"] and below["depth"] > sec["depth"])


def plain_text(text: str) -> str:
    """PDF ligatures (ﬁ → fi); no invisible format characters in stored text."""
    text, budget = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", ""), TextBudget()
    text = _spell_numbers(text)
    for at in range(0, len(text), 100_000):  # counted before it is built: NFKC can turn one character into many
        budget.take(len(unicodedata.normalize("NFKC", text[at : at + 100_000])))
    return unicodedata.normalize("NFKC", text).translate(INVISIBLE)


def removed_lines(text: str) -> int:
    """Lines of page furniture (running headers, footers, table of contents) that chunk_document leaves out."""
    return clean_lines(plain_text(text))[1]


def chunk_document(text: str) -> tuple[str | None, list[dict[str, str]]]:
    """Split by headings (## / §N / 1.2 Title) into atomic policy chunks of ≤ ~600 chars. Returns (title, chunks)."""
    return _split(text)[:2]


def pieces(texts: list[str]) -> list[str]:
    """For the reviewer: each piece once and short, and "…" when there are more than fit."""
    each = list(dict.fromkeys(plain_text(" ".join(t.split())) for t in texts if re.search(r"\w", t)))
    return [t if len(t) <= 120 else t[:119] + "…" for t in each[:30]] + ["…"] * (len(each) > 30)


def split_document(text: str) -> Split:
    title, chunks, removed = _split(text)
    return Split(title, chunks[:MAX_STAGE_CHUNKS], len(chunks), removed, text[:START_CHARS])


def _split(text: str) -> tuple[str | None, list[dict[str, str]], int]:
    text, budget = plain_text(text), TextBudget()
    budget.take(len(text))
    lines, removed = clean_lines(text)
    lines_in = _para_titles(lines)
    items = _list_items(lines_in)
    # "1. Host & VLAN Isolation" inside a §-structured document is a list/table item, not a heading
    explicit = any(HEAD_MD.match(ln) or _head_para(ln) for ln in lines_in)
    title: str | None = None
    sections: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    pre: list[str] = []

    def start(raw: str, number: str | None = None, depth: int | None = None) -> None:
        nonlocal cur
        m = NUM_TITLE.match(raw)
        if number is None and m:
            number, raw = m.group(1), m.group(2)
        label_title = (raw or "Abschnitt").strip(" #*:")
        cur = {"number": number or str(len(sections) + 1), "title": label_title or "Abschnitt", "lines": [], "depth": depth}
        sections.append(cur)

    for n, line in enumerate(lines_in):
        md = HEAD_MD.match(line)
        if md:
            if len(md.group(1)) == 1 and title is None and not sections:
                title = _md_title(md.group(2))
                continue
            start(_md_title(md.group(2)), depth=len(md.group(1)))
            continue
        pm = _head_para(line)
        if pm:
            start(pm.group(2).strip(), pm.group(1))
            continue
        nm = None if explicit or n in items else HEAD_NUM.match(line)
        if nm and (nm.group(2).endswith(",") or nm.group(2).count("(") != nm.group(2).count(")")):
            nm = None  # a wrapped line of running text: "(siehe Kapitel / 3 Schutzbedarf, …"
        if nm and (is_quantity_heading(nm.group(1), nm.group(2)) or MONTH_TITLE.match(nm.group(2))):
            nm = None
        if nm and cur and "." in cur["number"] and "." not in nm.group(1):  # after 8.7 comes 9; "1. Das Kennwort …" there is a list item
            nm = nm if 0 < int(nm.group(1)) - int(cur["number"].split(".")[0]) <= 2 else None
        if nm:
            start(nm.group(2), nm.group(1))
            continue
        (cur["lines"] if cur else pre).append(line)

    if sum(len(x.strip()) for x in pre) >= 15:  # headingless text becomes one "§0" chunk set
        sections.insert(0, {"number": "0", "title": "Vorbemerkung", "lines": pre})

    chunks: list[dict[str, str]] = []
    for sec, below in zip(sections, [*sections[1:], None]):
        if not any(re.search(r"\w", ln) for ln in sec["lines"]) and not _is_part_of(below, sec):
            sec["lines"] = [sec["title"]]  # "3 USB-Sticks sind verboten": nothing below it, so the heading is all there is
        parts = [p for p in _pack(_section_paragraphs(sec["lines"], f"§{sec['number']} {sec['title']}", budget)) if re.search(r"\w", p)]
        for k, content in enumerate(parts, start=1):
            suffix = f" (Teil {k})" if k > 1 else ""
            budget.take(len(sec["title"]) + len(content))
            chunks.append({"section": f"§{sec['number']} {sec['title']}{suffix}", "number": sec["number"], "content": content})
    return title, chunks, removed
