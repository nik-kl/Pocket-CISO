"""Document parsing: PDF (pdfplumber tables + layout-mode text, pypdf fallback), DOCX, Markdown/TXT."""
from __future__ import annotations

import html
import io
import itertools
import logging
import math
import re
import unicodedata
import zipfile
from bisect import bisect_left
from collections import Counter
from pathlib import Path
from typing import Any, NamedTuple

from ..config import ApiError, MAX_UPLOAD_BYTES
from ..search.normalize import split_sentences

logging.getLogger("pdfminer").setLevel(logging.ERROR)  # "Could not get FontBBox …" warnings flood the import output


ALLOWED_EXT = {".pdf", ".docx", ".md", ".txt"}
MAX_PDF_PAGES = 300
CELL_BREAK = "\ue000"  # private-use mark after a hyphen at a line end inside a table cell; clean.py resolves and removes it
PAGE_BREAK = "\n\n\f\n"  # kept in the text: running headers and footers are found at the page edges (clean.py)


def safe_doc_name(name: str) -> str:
    base = Path(unicodedata.normalize("NFC", name).replace("\\", "/")).name.strip()
    base = re.sub(r"[^\w.\-&,() ]", "_", base)[:120]  # keeps "IAM, Endgeräte & Wechselmedien (v2).pdf" readable
    if not re.search(r"\.[A-Za-z0-9]{1,5}$", base):
        base = base[:116] + ".txt"
    return base or "dokument.txt"


MAX_UNZIPPED_BYTES = 64 * 1024 * 1024
MAX_DOCX_TAGS = 3_000_000  # over all XML parts, counted before a tree is built (about 300 MB of memory)
MAX_DOCX_PARAGRAPHS = 50_000  # far above a 1000-page document
MAX_DOCX_COLUMNS = 63  # as in Word


MAX_TEXT_CHARS = 64_000_000


class TextBudget:
    """Text one document may produce. Titles, table headers and merged cells are repeated, so a small file can yield a lot."""

    def __init__(self) -> None:
        self.left = MAX_TEXT_CHARS

    def take(self, chars: int) -> None:
        self.left -= chars
        if self.left < 0:
            raise ApiError(413, "TOO_LARGE", "Das Dokument ergibt zu viel Text. Bitte teilen.")


def _check_zip_budget(data: bytes) -> None:
    """DOCX is a ZIP: reject archives whose declared uncompressed size is absurd *before* any parser allocates memory (zip bomb)."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        infos = archive.infolist()
    except zipfile.BadZipFile:
        raise ApiError(422, "DOCX_UNREADABLE", "Die Datei ist beschädigt oder kein echtes DOCX. Bitte neu exportieren. (BadZipFile)")
    if len(infos) > 2000 or sum(i.file_size for i in infos) > MAX_UNZIPPED_BYTES:
        raise ApiError(413, "DOCX_TOO_LARGE", "Die Datei ist entpackt zu groß. Bitte Bilder verkleinern oder das Dokument teilen.")
    try:
        tags = sum(archive.read(i).count(b"<") for i in infos)  # a part may have any name
    except Exception as e:  # noqa: BLE001 — wrong checksum or size, encrypted entry
        raise ApiError(422, "DOCX_UNREADABLE", f"Die Datei ist beschädigt oder kein echtes DOCX. Bitte neu exportieren. ({type(e).__name__})")
    if tags > MAX_DOCX_TAGS:
        raise ApiError(413, "DOCX_TOO_LARGE", "DOCX hat zu viele Elemente. Bitte das Dokument teilen.")


def parse_document(filename: str, data: bytes, scans: list[int] | None = None, struck: list[str] | None = None, crossed: list[str] | None = None,
                   unread: list[int] | None = None, unsure: list[int] | None = None) -> str:
    """`scans` receives the numbers of the PDF pages that are pictures: what they say is not in the text. `struck` receives struck-out
    text, which is left out, `crossed` text with a line through it that may be no strike: it stays. `unread` receives the numbers of the
    PDF pages with letters nobody can tell from the file: "\ufffd" stands for them. `unsure`: of the pages with a
    table in which it is not clear what label some values belong to; they have none."""
    scans = [] if scans is None else scans
    struck = [] if struck is None else struck
    crossed = [] if crossed is None else crossed
    unread = [] if unread is None else unread
    unsure = [] if unsure is None else unsure
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise ApiError(415, "UNSUPPORTED_TYPE", f"Dateityp {ext or '?'} nicht unterstützt (erlaubt: .pdf, .docx, .md, .txt).")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ApiError(413, "TOO_LARGE", f"Datei größer als {MAX_UPLOAD_BYTES // 1024 // 1024} MB.")
    if ext in (".md", ".txt"):
        for enc in ("utf-8-sig", "cp1252"):
            try:
                return _clean_text(data.decode(enc))
            except UnicodeDecodeError:
                continue
        return _clean_text(data.decode("utf-8", errors="replace"))
    if ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise ApiError(422, "PDF_ENCRYPTED", "Das PDF ist verschlüsselt. Bitte ohne Kennwortschutz speichern und erneut einreichen.")
            if len(reader.pages) > MAX_PDF_PAGES:  # refused, never cut: the rest would be missing without notice
                raise ApiError(413, "PDF_TOO_LONG", f"PDF hat {len(reader.pages)} Seiten, höchstens {MAX_PDF_PAGES} werden verarbeitet. Bitte das Dokument teilen.")
            pages = reader.pages
            try:
                return PAGE_BREAK.join(_plumber_pages(data, pages, scans, struck, crossed, unread, unsure))
            except Exception:  # noqa: BLE001 — pdfplumber failed on this file: pypdf layout heuristics for every page
                texts = [_all_text(p) for p in pages]
                struck.clear(), crossed.clear(), unread.clear(), unsure.clear()  # nothing was left out of this text
                scans[:] = [n for n, text in enumerate(texts, start=1) if not text.strip()]
                return PAGE_BREAK.join(texts)
        except (ApiError, MemoryError):
            raise
        except Exception as e:  # noqa: BLE001
            raise ApiError(422, "PDF_UNREADABLE", f"Die Datei ist beschädigt oder kein echtes PDF. Bitte neu exportieren. ({type(e).__name__})")
    _check_zip_budget(data)
    try:
        return _docx_to_text(data, struck)
    except (ApiError, MemoryError):
        raise
    except Exception as e:  # noqa: BLE001
        raise ApiError(422, "DOCX_UNREADABLE", f"Die Datei ist beschädigt oder kein echtes DOCX. Bitte neu exportieren. ({type(e).__name__})")


# ── plain text / Markdown: export remnants and text tables ──
# Intranet/HTML exports leave entities and line-break tags ("&nbsp;", "&amp;", "<br>"); text tables come as Markdown pipe
# tables with blank lines between rows and wrapped cells, or as ASCII tables without outer pipes ("a | b" over "---+---").
# Both are normalised to one Markdown table so the chunker writes one "Spalte: Wert" statement per row.
HTML_BREAK = re.compile(r"<\s*(?:br|/p|p)\s*(?:/\s*)?>", re.I)
PIPE_ROW = re.compile(r"^\s*\|.*\|\s*$")
MD_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
ASCII_SEP = re.compile(r"^\s*[-=]{3,}(?:\s*[+|]\s*[-=]{3,})+\s*$")


def _is_md_sep(line: str) -> bool:
    return bool(MD_SEP.match(re.sub(r"\s+", " ", line)))  # linear on long lines


def _clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if re.search(r"&(?:[a-z]+|#\d+);|<\s*(?:br|p)\b", text, re.I):
        text = html.unescape(HTML_BREAK.sub("\n", text)).replace("\xa0", " ")
    return _text_tables("\n".join(_ascii_tables(text.split("\n"))))


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _ascii_tables(lines: list[str]) -> list[str]:
    """'Header | Header' over a '----+----' line and rows with the same number of ' | ' → Markdown pipe table."""
    out: list[str] = []
    i = 0
    while i < len(lines):
        head = lines[i]
        if i + 1 < len(lines) and " | " in head and not PIPE_ROW.match(head) and ASCII_SEP.match(lines[i + 1]):
            n = len(_cells(head))
            j = i + 2
            rows = []
            while j < len(lines) and " | " in lines[j] and len(_cells(lines[j])) == n:
                rows.append(_cells(lines[j]))
                j += 1
            if rows:
                out += ["| " + " | ".join(_cells(head)) + " |", "|" + "---|" * n] + ["| " + " | ".join(r) + " |" for r in rows]
                i = j
                continue
        out.append(head)
        i += 1
    return out


def _merge_cells(rows: list[list[str]]) -> list[str]:
    merged: list[list[str]] = [[] for _ in range(max(len(r) for r in rows))]
    for r in rows:
        for k, c in enumerate(r):
            if c and merged[k]:  # _join_cell looks at the end of the text so far only
                c = _join_cell(merged[k][-1][-2:], c)[len(merged[k][-1][-2:]):]
            if c:
                merged[k].append(c)
    return ["".join(m) for m in merged]


def _text_tables(text: str) -> str:
    """Markdown pipe tables: blank lines between rows are dropped; with blank lines the lines between two blank lines are
    one row (wrapped cells), without them a line with an empty first cell continues the row above."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        if not (PIPE_ROW.match(lines[i]) and i + 1 < len(lines) and _is_md_sep(lines[i + 1])):
            out.append(lines[i])
            i += 1
            continue
        n = len(_cells(lines[i]))
        groups: list[list[list[str]]] = [[]]
        j, gaps = i + 2, False
        while j < len(lines):
            if PIPE_ROW.match(lines[j]) and len(_cells(lines[j])) == n:
                groups[-1].append(_cells(lines[j]))
                j += 1
            elif not lines[j].strip():
                k = j
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if k < len(lines) and PIPE_ROW.match(lines[k]) and len(_cells(lines[k])) == n and not _is_md_sep(lines[k]):
                    gaps, j = True, k
                    if groups[-1]:
                        groups.append([])
                else:
                    break
            else:
                break
        groups = [g for g in groups if g]
        if gaps:
            body = [_merge_cells(g) for g in groups]
        else:
            joined: list[list[list[str]]] = []
            for r in (r for g in groups for r in g):
                if joined and not r[0] and any(r):
                    joined[-1].append(r)
                else:
                    joined.append([r])
            body = [_merge_cells(g) for g in joined]
        out += [lines[i], lines[i + 1]] + ["| " + " | ".join(r) + " |" for r in body]
        i = j
    return "\n".join(out)


PAGE_FOOTER = re.compile(r"\b(?:Seite|Page)\s+\d+\s+(?:von|of)\s+\d+\s*$", re.I)  # only the counter: a version beside it stays
LAYOUT_CELL = re.compile(r"\S+(?: {1,2}\S+)*")  # a cell = words separated by ≤ 2 spaces; columns are ≥ 3 spaces apart


def _layout_cells(line: str) -> list[tuple[int, str]]:
    return [(m.start(), m.group(0)) for m in LAYOUT_CELL.finditer(line)]


def _join_cell(a: str, b: str) -> str:
    if not a:
        return b
    if not re.search(r"\w-$", a) or not b[:1].isalnum():
        return f"{a} {b}"
    return a + (CELL_BREAK if b[0].islower() else "") + b  # "ERP-" + "Auftragsbearbeitung"; "Umset-" + "zung": clean.py decides


LAYOUT_TOL = 8  # max. distance (characters) between a cell and its column start; centred cells drift a few characters


def _layout_rows(block: list[str], starts: list[int], one_value: bool = False) -> list[str] | None:
    """Cells → columns. None when any assignment is uncertain (cell far from every column start, reaching into the next
    column, or two cells of one line in the same column): the block is then treated as running text, never as a table
    with values in the wrong column. one_value: rows split without blank lines — a second line carrying a number into a
    cell that already has one is a merged row, not a wrapped cell (uncertain → None)."""
    cols = [""] * len(starts)
    for line in block:
        used: set[int] = set()
        for pos, text in _layout_cells(line):
            k = min(range(len(starts)), key=lambda j: (abs(starts[j] - pos), j))
            if abs(starts[k] - pos) > LAYOUT_TOL or k in used or (k + 1 < len(starts) and pos + len(text) > starts[k + 1] + 1):
                return None
            if one_value and re.search(r"\d", cols[k]) and re.search(r"\d", text):
                return None
            used.add(k)
            cols[k] = _join_cell(cols[k], text)
    return [c.replace("|", "\\|").strip() for c in cols]


CONT_END = re.compile(r"(?:[-/&,+(]|\b(?:or|and|und|oder|with|mit|of|der|des|für|for))$")


def _continues(prev: dict[int, str], cells: list[tuple[int, str]], starts: list[int]) -> bool:
    """Visible evidence that a line continues the cells above it: a cell above ends open ('ChaCha20-', 'Storage /', 'und',
    an unclosed bracket) or a cell starts lower case / with a closing bracket."""
    for pos, text in cells:
        k = min(range(len(starts)), key=lambda j: (abs(starts[j] - pos), j))
        above = prev.get(k, "")
        if text[:1].islower() or text[:1] == ")" or (above and (CONT_END.search(above) or above.count("(") > above.count(")"))):
            return True
    return False


def _row_groups(block: list[str], starts: list[int], header: bool) -> list[list[str]] | None:
    """Lines of a table without blank lines between rows → one line group per row, via the first column. A line without a
    first-column cell continues the current row (wrapped cells); a line with one starts a new row when it fills every
    column and shows no continuation evidence (_continues), continues the row when it shows such evidence, and is
    uncertain otherwise (partial line, capitalised: new row with an empty cell or a wrapped first cell?) → None, i.e.
    running text. Rows must also agree on numeric columns: a row without a number in a column where every other row has
    one is a wrapped line split off by mistake → None."""
    groups: list[list[str]] = []
    prev: dict[int, str] = {}
    for line in block:
        cells = _layout_cells(line)
        if not cells:
            continue
        first = abs(cells[0][0] - starts[0]) <= LAYOUT_TOL
        if groups and (not first or _continues(prev, cells, starts)):
            groups[-1].append(line)
        elif not groups or len(cells) == len(starts):
            groups.append([line])
            prev = {}
        else:
            return None
        for pos, text in cells:
            prev[min(range(len(starts)), key=lambda j: (abs(starts[j] - pos), j))] = text
    body = [_layout_rows(g, starts) for g in groups[1 if header else 0:]]
    if len(body) >= 2 and all(r is not None for r in body):
        for k in range(len(starts)):
            numeric = [bool(re.search(r"\d", r[k])) for r in body if r is not None and r[k]]
            if len(numeric) >= 3 and sum(numeric) == len(numeric) - 1:
                return None
    return groups


def _pdf_page_text(page: Any) -> str:
    """pypdf page → text via layout mode (_layout_md); plain extraction when the layout mode yields nothing."""
    try:
        raw = page.extract_text(extraction_mode="layout") or ""
    except Exception:  # noqa: BLE001 — older pypdf / odd fonts
        raw = ""
    if not raw.strip():
        return page.extract_text() or ""
    return _layout_md(raw)


def _layout_md(raw: str) -> str:
    """Layout-mode text keeps table columns: blocks with ≥ 3 aligned cells become Markdown tables (header + one row
    per blank-line separated block), two-line KPI boxes (values over UPPERCASE labels) become one-row tables."""
    blocks: list[list[str]] = []
    cur: list[str] = []
    for line in raw.split("\n"):
        line = line.rstrip()
        if PAGE_FOOTER.search(line):  # a block of its own; clean.py keeps what stands beside the counter once
            blocks += [cur, [line]] if cur else [[line]]
            cur = []
            continue
        if line.strip():
            cur.append(line)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    out: list[str] = []
    i = 0
    while i < len(blocks):
        head = blocks[i]
        widest = max(head, key=lambda ln: len(_layout_cells(ln)))
        if len(_layout_cells(widest)) >= 3:
            rows = []
            j = i + 1
            while j < len(blocks) and len(_layout_cells(blocks[j][0])) >= 2:
                rows.append(blocks[j])
                j += 1
            starts = [p for p, _ in _layout_cells(widest)]
            header, body = None, []
            if rows and len(head) <= 3:
                header = _layout_rows(head, starts)
                # rows separated by blank lines: one block = one row (wrapped cells may fill every column); a single
                # block after the header holds all rows without blank lines and is split by the first column
                groups = _row_groups(rows[0], starts, False) if len(rows) == 1 else rows
                tight = len(rows) == 1
                body = [_layout_rows(g, starts, tight) for g in groups] if groups else []
            elif not rows and len(head) >= 3:  # whole table in one block: header row + ≥ 2 rows split by the first column
                groups = _row_groups(head, starts, True)
                if groups and len(groups) >= 3:
                    header = _layout_rows(groups[0], starts)
                    body = [_layout_rows(g, starts, True) for g in groups[1:]]
            if header is not None and body and all(x is not None for x in body):
                out += ["", "| " + " | ".join(header) + " |", "|" + "---|" * len(starts)]
                out += ["| " + " | ".join(x) + " |" for x in body if x is not None] + [""]
                i = j
                continue
            if len(head) == 2:
                vals, labels = (_layout_cells(head[0]), _layout_cells(head[1]))
                letters = re.sub(r"[^A-Za-zÄÖÜäöüß]", "", head[1])
                centred = all(lp - 2 <= vp + len(vt) / 2 <= lp + len(lt) + 2 for (vp, vt), (lp, lt) in zip(vals, labels))
                if len(vals) == len(labels) and letters and letters.isupper() and centred:
                    out += ["", "| " + " | ".join(t for _, t in labels) + " |", "|" + "---|" * len(labels), "| " + " | ".join(t for _, t in vals) + " |", ""]
                    i += 1
                    continue
        out += [re.sub(r"\s{2,}", " ", ln.strip()) for ln in head] + [""]
        i += 1
    return "\n".join(out)


# ── pdfplumber tables (class b: ruled tables with wrapped cells and headers fall apart in the layout text) ──
# Per page: ruled tables (lines strategy). Cells are joined across line breaks, a header spread over two rows is merged, a
# table continued on the next page (same column positions, first on the page) keeps its header (a repeated header row is
# dropped). Text above/between/below tables goes through the layout heuristics as before; a page without ruled tables, or
# a pdfplumber error, uses the pypdf path unchanged. pdfplumber's text strategy is not used: on borderless tables it cut
# words across columns and assigned uncertain rows ("kau | m spuerbar"), where the layout heuristics keep running text.
LINES = {"vertical_strategy": "lines", "horizontal_strategy": "lines"}


def _cell(text: str | None) -> str:
    out = ""
    for part in (text or "").split("\n"):
        out = _join_cell(out, part.strip()) if part.strip() else out
    return out.replace("|", "\\|")


class _Rows(NamedTuple):
    """A ruled table in clean rows."""
    rows: list[list[str]]
    cols: list[float]  # left edge of each column
    wide: list[dict[int, int]]  # for each row: column → last column its cell reaches over
    used: list[int]  # which rows of the grid they are; empty ones are left out
    deep: bool  # a label reaches down beside the second row, none further: that one holds labels too
    labels: list[str]  # the cells of the first row
    unsure: bool  # a value stands below two labels and it is not clear which one is its own: it has none


def _table_rows(raw: list[list[str | None]], table: Any, head: bool = True, back: bool = False) -> _Rows:
    """What stands in one column is decided by where the cells stand on the page: the number of a grid column says nothing where one
    row is drawn with more lines than another. head: the first row holds labels; a value gets those above it, one over several columns
    counts for each, several above one column are one (back: from right to left). A cell that reaches down counts for each of its rows."""
    own = [[_cell(c) for c in r] for r in raw]
    grid = [row.cells for row in table.rows]
    xs, tops = sorted({c[0] for c in table.cells}), [row.bbox[1] for row in table.rows]
    at: list[list[tuple[int, int] | None]] = [[None] * len(xs) for _ in grid]  # for each place in the grid the cell that covers it
    for i, row in enumerate(grid):
        for k, c in enumerate(row):
            if c:
                for n in range(i, bisect_left(tops, c[3] - 1, i)):
                    for m in range(k, bisect_left(xs, c[2] - 0.1, k)):
                        at[n][m] = at[n][m] or (i, k)
    text = lambda p: own[p[0]][p[1]] if p else ""  # noqa: E731
    span = lambda p: (grid[p[0]][p[1]][0], grid[p[0]][p[1]][2])  # noqa: E731
    used = [i for i, row in enumerate(at) if any(text(p) for p in row)]
    if not used:
        return _Rows([], [], [], [], False, [], False)
    body = used[1:] if head else used

    groups: list[list[int]] = []  # grid columns that are one column, and the strip that all their values share
    strips: list[tuple[float, float]] = []
    for k in range(len(xs)):
        cells = {p for i in body if text(p := at[i][k])}
        lo, hi = max((span(p)[0] for p in cells), default=-math.inf), min((span(p)[1] for p in cells), default=math.inf)
        if groups:
            g = groups[-1]
            if any(at[i][k] != at[i][g[-1]] for i in body):  # a line between them: one column only if one of them is padding
                both = any(text(at[i][k]) and any(text(at[i][m]) and at[i][m] != at[i][k] for m in g) for i in used)
                label = [span(p) for m in (*g, k) if head and text(p := at[used[0]][m])]
                left, right = max([lo, strips[-1][0], *(x[0] for x in label)]), min([hi, strips[-1][1], *(x[1] for x in label)])
                one = not both and left < right - 1
            else:
                one = True
            if one:
                g.append(k)
                strips[-1] = max(lo, strips[-1][0]), min(hi, strips[-1][1])
                continue
        groups.append([k])
        strips.append((lo, hi))

    unsure = False
    rows, wide = [], []
    for i in used:
        row, reach = [], {}
        if head and i == used[0]:
            labels = [span(p) + (text(p),) for p in dict.fromkeys(at[i]) if text(p)]
            for g, (lo, hi) in zip(groups, strips):
                if math.isinf(lo):
                    lo, hi = xs[g[0]], xs[g[-1] + 1] if g[-1] + 1 < len(xs) else table.bbox[2]
                above, clear = "", True
                for x0, x1, label in reversed(labels) if back else labels:
                    shared, least = min(hi, x1) - max(lo, x0), min(hi - lo, x1 - x0)
                    if shared >= min(0.9 * least, least - 3):
                        above = _join_cell(above, label) if above else label
                    elif shared > max(3, 0.1 * least):
                        clear = False
                unsure = unsure or not clear
                row.append(above if clear else "")
        else:
            last = None
            for j, g in enumerate(groups):
                cells = [p for p in dict.fromkeys(at[i][k] for k in g) if text(p)]
                if cells and cells[0] == last:  # goes on from the column before
                    reach[start] = j
                    row.append("")
                    continue
                row.append(text(cells[0]) if cells else "")
                last, start = (cells[0] if cells else None), j
        rows.append(row)
        wide.append(reach)
    keep = [j for j in range(len(groups)) if any(r[j] for r in rows)]
    new = {j: n for n, j in enumerate(keep)}
    ends = lambda reach: {new[j]: max(new[m] for m in keep if m <= e) for j, e in reach.items() if j in new}  # noqa: E731
    return _Rows([[r[j] for j in keep] for r in rows], [xs[groups[j][0]] for j in keep], [ends(x) for x in wide], used,
                 head and len(used) > 2 and any(text(p) for p in {*at[used[0]]} & {*at[used[1]]}) and not any(text(p) for p in {*at[used[0]]} & {*at[used[2]]}), [text(p) for p in dict.fromkeys(at[used[0]]) if text(p)], unsure)


ORDINAL = re.compile(r"\(?(\d{1,3})[.)]?")
EDGE = 0.1  # of the page height, above and below: where running headers and footers stand
MAX_LABEL = 60  # characters of a column label; a longer first row is data


def _header_rows(rows: list[list[str]], marked: bool, deep: bool = False) -> int:
    """How many rows are the header; marked: the first row looks different from the second (bold, colour, shading, table
    style). 0: it does not, and the table is a form ("Version | 2.1") or its cells are too long for labels: then no value gets
    another row's text as its label. 2: one label over several columns or beside both rows (deep), or empty cells in an unmarked first row, above a
    second row of labels without numbers."""
    first, second = (ORDINAL.fullmatch(r[0]) for r in rows[:2])
    if first and second and int(second[1]) == int(first[1]) + 1:
        return 0  # "1.", "2.": the first row is already the first item
    if not marked and (len(rows[0]) == 2 or any(len(c) > MAX_LABEL for c in rows[0])):
        return 0
    over = deep or any(a and a == b for a, b in zip(rows[0], rows[0][1:])) or ("" in rows[0] and not marked)
    if len(rows) >= 3 and over and all(c and len(c) <= MAX_LABEL and not re.search(r"\d", c) for c in rows[1]):
        return 2
    return 1


def _differ(a: tuple[list[Any], Any], b: tuple[list[Any], Any], form: bool) -> bool:
    """Do two table rows look different? form (two columns): only cells filled in both count, so that an empty value beside a
    label is no other look; where no cell stands below another one (padded header cells), and in wider tables, all filled cells."""
    both = [(x, y) for x, y in zip(a[0], b[0]) if x is not None and y is not None]
    if form and both:
        return a[1] != b[1] or any(x != y for x, y in both)
    return a[1] != b[1] or [x for x in a[0] if x is not None] != [y for y in b[0] if y is not None]


def _look(page: Any, row: Any) -> tuple[list[tuple[bool, set[str]] | None], set[str]]:
    """What a table row looks like: bold or not and text colours per cell (None: empty), background colours."""
    cells: list[tuple[bool, set[str]] | None] = []
    for box in row.cells:
        ok = box is not None and box[2] - box[0] > 1 and box[3] - box[1] > 1
        chars = [c for c in page.crop(box, strict=False).chars if c["text"].strip()] if ok else []
        cells.append((sum("bold" in c["fontname"].lower() for c in chars) > len(chars) / 2, {str(c.get("non_stroking_color")) for c in chars}) if chars else None)
    x0, top, x1, bottom = row.bbox
    fills = {str(r.get("non_stroking_color")) for r in page.rects if r.get("fill") and r["bottom"] - r["top"] > 0.6 * (bottom - top)
             and r["top"] < (top + bottom) / 2 < r["bottom"] and r["x1"] - r["x0"] > 5 and r["x0"] < x1 and r["x1"] > x0}
    return cells, fills


def _labelled(header: list[str], body: list[list[str]], wide: list[dict[int, int]], first: list[str]) -> list[str]:
    """Markdown tables of the rows. A value over columns with different labels has none of them: such rows are a table of their own.
    first: the labels as the file has them; they come first, as text, if one would not be said with any value."""
    own = [{j for j, end in reach.items() if len({x for x in header[j:end + 1] if x}) > 1} for reach in wide]
    said = " ".join({header[j] for apart, row in zip(own, body) for j, c in enumerate(row) if c and j < len(header) and j not in apart})
    out = [] if all(x in said for x in first) else _md_table([], [["; ".join(first)]])
    for apart, rows in itertools.groupby(zip(own, body), key=lambda x: x[0]):
        labels = ["" if j in apart else x for j, x in enumerate(header)]
        out += _md_table(labels if any(labels) else [], [row for _, row in rows])
    return out


def _same_columns(a: list[float], b: list[float]) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= 3 for x, y in zip(a, b))


def _md_table(header: list[str], body: list[list[str]]) -> list[str]:
    return ["", *(["| " + " | ".join(header) + " |", "|" + "---|" * len(header)] if header else [])] + ["| " + " | ".join(r) + " |" for r in body] + [""]


def _is_scan(page: Any, words: list[dict[str, Any]]) -> bool:
    """A page that is mostly picture and has at most a stamp or page number as text. A scan with a text layer (OCR) has words."""
    covered = sum((i["x1"] - i["x0"]) * (i["bottom"] - i["top"]) for i in page.images)
    return covered > 0.5 * float(page.width * page.height) and sum(len(w["text"]) for w in words) < 100


Grid = tuple[tuple[float, float, float, float], list[tuple[Any, list[Any]]]]  # a table: its box and for each row the box and the cells
CID = re.compile(r"\(cid:\d+\)")  # what pdfminer writes for a glyph without a letter
SYMBOL_FONT = re.compile(r"symbol|dingbats|wingdings|webdings", re.I)
RAISED = str.maketrans("0123456789+-−()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁽⁾")  # plain_text() keeps them apart from the number before them: 10⁶ is not 106


# Letters of symbol fonts that a PDF names by their place in the font (U+F0xx) → what they show, by the published tables of these fonts.
# A cross stays a cross: whether it says yes or no is up to the document.
SYMBOLS = {
    "wingdings2": {0x4F: "✗", 0x50: "✓", 0x51: "☒", 0x52: "☑", 0x53: "☒", 0x54: "☒", 0xA3: "☐"},
    "wingdings": {0x6F: "☐", 0x71: "☐", 0x72: "☐", 0x78: "☒", 0xA8: "☐", 0xFB: "✗", 0xFC: "✓", 0xFD: "☒", 0xFE: "☑", 0xE0: "→", 0xF0: "⇨"},
    "webdings": {0x61: "✓", 0x63: "☐", 0x72: "✗"},
    "dingbats": {0x33: "✓", 0x34: "✓", 0x35: "✗", 0x36: "✗", 0x37: "✗", 0x38: "✗", 0x6F: "☐", 0x70: "☐", 0x71: "☐", 0x72: "☐"},
    "symbol": {0xA3: "≤", 0xAE: "→", 0xB0: "°", 0xB1: "±", 0xB3: "≥", 0xB4: "×", 0xB9: "≠", 0xBB: "≈"},
}
MARKS = {"wingdings2": {0x95, 0x96, 0x97, 0x98}, "wingdings": {0x6C, 0x6E, 0x73, 0x75, 0x76, 0x77, 0x9F, 0xA7, 0xD8, 0xE8}, "webdings": {0x3D, 0x67, 0x6E},
         "dingbats": {0x6C, 0x6E, 0x75, 0x76, 0xE4}, "symbol": {0xA7, 0xA8, 0xB7}}  # list marks; chunk.py knows them


def _read_symbols(page: Any) -> bool:
    """Ticks, crosses and boxes become characters; one that no table explains becomes "\ufffd". True if there were any."""
    found = False
    for c in page.chars:
        if not (len(c["text"]) == 1 and 0xF020 <= ord(c["text"]) <= 0xF0FF):
            continue
        name = re.sub(r"[^a-z0-9]", "", c["fontname"].lower().split("+")[-1])
        font = None if name.startswith(("segoe", "wingdings3")) else next((f for f in SYMBOLS if f in name), None)  # those have other tables
        code = ord(c["text"]) - 0xF000
        if font and code not in MARKS[font]:
            c["text"], found = SYMBOLS[font].get(code, "\ufffd"), True
    return found


def _baseline(c: dict[str, Any]) -> float:
    return c["y0"] + 0.2 * c["size"]  # letters reach about that far below it in every common font; c["matrix"] leaves a rise out


def _raise_digits(chars: list[dict[str, Any]]) -> bool:
    """Small digits above the line become superscript characters on it. shortcut: only where the file writes them right after
    their number or word, as Word, LibreOffice, browsers and LaTeX do; look for the neighbour by position if others turn up."""
    base, found = None, False
    for c in chars:
        if not c["upright"] or not c["text"].strip():
            continue
        if base and c["text"] in "0123456789+-−()" and c["size"] <= 0.9 * base["size"] and -0.2 < (c["x0"] - end) / base["size"] < 0.5 and \
                0.15 < (_baseline(c) - _baseline(base)) / base["size"] < 0.7:
            c["text"] = c["text"].translate(RAISED)
            c.update({k: base[k] for k in ("top", "bottom", "doctop", "y0", "y1")})
            found = True
        else:
            base = c
        end = c["x1"]
    return found


def _drop_struck(page: Any, struck: list[str], crossed: list[str]) -> bool:
    """Leaves out text with a line through its middle that begins and ends with it. A longer line may be a table border or a rule:
    that text stays and is only named. An underline runs below the letters, a border above or below them."""
    rows: dict[int, list[dict[str, Any]]] = {}  # by the height of the middle of the letters, in steps of 4 pt
    middle = lambda c: (c["top"] + c["bottom"]) / 2  # noqa: E731
    for c in page.chars:
        if c["upright"] and c["text"].strip():
            rows.setdefault(int(middle(c) // 4), []).append(c)
    gone: set[int] = set()
    lines = [(o, o["stroking_color"]) for o in page.lines] + [(o, o["non_stroking_color"] if o["fill"] else o["stroking_color"]) for o in page.rects]
    for o, colour in lines:
        y, thick = (o["top"] + o["bottom"]) / 2, o["bottom"] - o["top"]
        if thick > 3 or colour in (1, (1,), (1, 1, 1), (0, 0, 0, 0)):  # white: nobody sees it
            continue
        on = [c for k in range(int(y // 4) - 2, int(y // 4) + 3) for c in rows.get(k, ())
              if abs(middle(c) - y) <= 0.15 * c["size"] and thick < 0.2 * c["size"] and o["x0"] - 1 <= (c["x0"] + c["x1"]) / 2 <= o["x1"] + 1]
        if not on:
            continue
        size = max(c["size"] for c in on)
        if min(c["x0"] for c in on) - o["x0"] > size or o["x1"] - max(c["x1"] for c in on) > size:
            crossed += _runs(page.chars, {id(c) for c in on})
        else:
            gone |= {id(c) for c in on} | {id(o)}
    if gone:
        struck += _runs(page.chars, gone)
        for kind in ("char", "line", "rect"):  # the line too: it is no table border
            page.objects[kind] = [x for x in page.objects.get(kind, []) if id(x) not in gone]
    return bool(gone)


def _mark_unread(page: Any, tables: list[Any]) -> bool:
    """Glyphs of a font that does not say which letters they are become "\ufffd", never a code or a guessed letter. True if any is left.
    Only the mark of a list becomes "•": the one such glyph of a symbol font on this page, more than once, always first in its line
    with a gap behind it, and in no table (there it may be a tick)."""
    fonts: dict[str, list[dict[str, Any]]] = {}
    for c in page.chars:
        if CID.fullmatch(c["text"]) or c["text"] == "\ufffd":
            fonts.setdefault(c["fontname"], []).append(c)
    marks = [f for f, cs in fonts.items() if SYMBOL_FONT.search(f) and 1 < len(cs) <= 200 and len({c["text"] for c in cs}) == 1]
    grids = [t.bbox for t in tables if len(t.cells) > 1]
    words = page.extract_words() if marks else []

    def leads(c: dict[str, Any]) -> bool:
        x, y = (c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2
        line = [w for w in words if w["top"] < y < w["bottom"]]
        right = [w["x0"] - c["x1"] for w in line if w["x0"] >= c["x1"] - 1]
        return bool(right) and min(right) > 0.6 * c["size"] and not any(w["x0"] < c["x0"] - 1 for w in line) and \
            not any(b[0] < x < b[2] and b[1] < y < b[3] for b in grids)

    left = False
    for f, cs in fonts.items():
        mark = f in marks and all(leads(c) for c in cs)
        for c in cs:
            c["text"] = "•" if mark else "\ufffd"
        left = left or not mark
    return left


def _mirrored(c: dict[str, Any]) -> bool:
    a, b, cc, d, _, _ = c["matrix"]
    return a * d - b * cc < 0


def _angle(c: dict[str, Any]) -> int:
    """Direction the text runs in, in degrees against the clock (a negative font size turns it round). 0 too for a slightly crooked scan."""
    a = round(math.degrees(math.atan2(c["matrix"][1], c["matrix"][0])) + (180 if c["adv"] < 0 else 0)) % 360
    near = round(a / 90) * 90
    return near % 360 if abs(a - near) <= 10 else a


def _set_upright(page: Any, angle: int) -> Any:
    from pdfplumber.page import Page

    obj = page.page_obj
    obj.rotate = (page.rotation + angle) % 360
    obj.attrs = {**obj.attrs, "Rotate": obj.rotate}
    return Page(page.pdf, obj, page.page_number, page.initial_doctop)


def _take_turned(page: Any, grids: list[Grid]) -> tuple[list[dict[str, Any]], bool]:
    """Takes turned text out of the page → its lines in reading order: text, centre (x, y), angle, position along (start, end) and
    across the reading direction, size. True: letters that each stand at an angle of their own (text on a curve) have no order that
    is certain, "\ufffd" stands for them."""
    groups: dict[int, list[tuple[float, float, float, dict[str, Any]]]] = {}
    for c in page.chars:
        if angle := _angle(c):
            a, b, _, _, e, f = c["matrix"] if c["adv"] >= 0 else [-v for v in c["matrix"][:4]] + list(c["matrix"][4:])
            scale = math.hypot(a, b) or 1.0
            start, wide = (e * a + f * b) / scale, abs(c["adv"]) * scale
            cos, sin = abs(a) / scale, abs(b) / scale  # the box of a turned letter → its font size
            c["size"] = (c["width"] - wide * cos) / sin if sin > cos else (c["height"] - wide * sin) / cos
            groups.setdefault(angle, []).append(((f * a - e * b) / scale * (-1 if _mirrored(c) else 1), start, start + wide, c))
    for c in page.chars:
        c["upright"] = True  # those that stay: pdfminer takes rounding errors in the matrix for turned text
    if not groups:
        return [], False
    page.objects["char"] = [c for c in page.chars if not _angle(c)]
    lines: list[dict[str, Any]] = []
    single: list[dict[str, Any]] = []
    for angle, chars in groups.items():
        rows: list[list[tuple[float, float, float, dict[str, Any]]]] = []
        for x in sorted(chars, key=lambda x: -x[0]):
            if rows and rows[-1][-1][0] - x[0] <= 0.3 * x[3]["size"]:
                rows[-1].append(x)
            else:
                rows.append([x])
        for row in rows:
            row.sort(key=lambda x: x[1])
            pieces: list[list[tuple[float, float, float, dict[str, Any]]]] = []
            for x in row:
                gap = x[1] - pieces[-1][-1][2] if pieces else 0.0
                if not x[3]["text"].strip():
                    continue
                if pieces and (gap <= 0.1 * x[3]["size"] or gap <= 1.5 * x[3]["size"] and _cell_of(grids, x[3]) == _cell_of(grids, pieces[-1][-1][3])):
                    pieces[-1].append(x)
                else:
                    pieces.append([x])
            for piece in pieces:
                text, end = "", piece[0][1]
                for _, start, stop, c in piece:
                    text += (" " if start - end > 0.2 * c["size"] else "") + ("\ufffd" if CID.fullmatch(c["text"]) else c["text"])
                    end = stop
                if not (text := " ".join(text.split())):
                    continue
                cs = [x[3] for x in piece]
                box = {"x0": min(c["x0"] for c in cs), "x1": max(c["x1"] for c in cs), "top": min(c["top"] for c in cs), "bottom": max(c["bottom"] for c in cs)}
                line = {"text": text, "cell": _cell_of(grids, box), "x": round(box["x0"]), "y": round(box["top"]), "angle": angle, "across": piece[0][0],
                        "start": piece[0][1], "end": end, "size": cs[0]["size"]}
                (single if angle % 90 and len(text) == 1 else lines).append(line)
    if len(single) > 2:
        lines.append({**single[0], "text": "\ufffd"})
        return lines, True
    return lines + single, False


def _grid(table: Any) -> Grid:
    return table.bbox, [(row.bbox, row.cells) for row in table.rows]


def _cell_of(grids: list[Grid], box: dict[str, Any]) -> tuple[int, int, int] | None:
    """(table, row, column) the middle of the box stands in."""
    x, y = (box["x0"] + box["x1"]) / 2, (box["top"] + box["bottom"]) / 2
    for n, ((x0, top, x1, bottom), rows) in enumerate(grids):
        if x0 <= x <= x1 and top <= y <= bottom:
            for i, (edge, cells) in enumerate(rows):
                if edge[1] <= y <= edge[3]:
                    for k, c in enumerate(cells):
                        if c and c[0] <= x <= c[2] and c[1] <= y <= c[3]:
                            return n, i, k
    return None


def _place(ln: dict[str, Any]) -> tuple[Any, ...]:
    return ln["text"], ln["angle"], ln["x"] // 4, ln["y"] // 4


def _with_turned(pages: list[str], turned: list[list[dict[str, Any]]]) -> list[str]:
    """Page texts with their turned lines outside of tables. Lines close to each other are one paragraph, written as a list item: a
    margin tab ("7 Entsorgung") is no heading of the text beside it. They go between two paragraphs near the middle of the page: at
    its edges clean.py looks for running lines and for text that goes on over the page break. A line at the same place of ≥ 3 and ≥
    half of the pages stays once, as in clean.py."""
    count = Counter(p for lines in turned for p in {_place(ln) for ln in lines})
    seen: set[tuple[Any, ...]] = set()
    out: list[str] = []
    for text, all_lines in zip(pages, turned):
        add: list[str] = []
        last: dict[str, Any] | None = None
        for ln in all_lines:
            place = _place(ln)
            if place in seen and count[place] >= max(3, len(pages) / 2):
                continue
            seen.add(place)
            if last and ln["angle"] == last["angle"] and 0 < last["across"] - ln["across"] < 1.8 * ln["size"] and \
                    ln["start"] < last["end"] and last["start"] < ln["end"]:
                add[-1] = _join_cell(add[-1], ln["text"])
            else:
                add += ["", f"- {ln['text']}"]
            last = ln
        if add:
            lines = text.split("\n")
            full = [i for i, ln in enumerate(lines) if ln.strip()]
            inner = range(full[0] + 1, full[-1] + 1) if full else range(0)
            gaps = [i for i in inner if not lines[i].strip()] or [i for i in inner if lines[i - 1].rstrip().endswith((".", "!", "?", ":"))]
            at = min(gaps, key=lambda i: abs(i - len(lines) / 2), default=len(lines))
            text = "\n".join([*lines[:at], *add, "", *lines[at:]])
        out.append(text)
    return out


def _runs(chars: list[dict[str, Any]], ids: set[int]) -> list[str]:
    """The text of the marked characters, a piece for each run of neighbours; blanks between them belong to it."""
    out, text, on = [], "", False
    for c in chars:
        if id(c) in ids or on and not c["text"].strip():
            text, on = text + c["text"], True
        elif on:
            out.append(text.strip())
            text, on = "", False
    return [*out, text.strip()] if on else out


def _plumber_pages(data: bytes, pypdf_pages: list[Any], scans: list[int], struck: list[str], crossed: list[str], unread: list[int],
                   unsure: list[int]) -> list[str]:
    import pdfplumber

    out: list[str] = []
    aside: list[list[dict[str, Any]]] = []  # turned lines outside of tables, for each page
    prev: dict[str, Any] | None = None  # last table of the previous page: header + column x positions
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for n, page in enumerate(pdf.pages[: len(pypdf_pages)]):
            if n:
                pdf.pages[n - 1].close()  # frees its characters and lines; the next page needs only `prev`
            letters = [c for c in page.chars if c["text"].strip()]
            angles = Counter(_angle(c) for c in letters if not _mirrored(c))
            most = max(angles, key=angles.__getitem__, default=0)
            if most in (90, 180, 270) and angles[most] > len(letters) / 2:  # the page lies on its side: read it from there
                page.close()
                page = pdf.pages[n] = _set_upright(page, most)
            else:
                most = 0
            if _is_scan(page, page.extract_words()):
                scans.append(n + 1)
            marked_up = [_drop_struck(page, struck, crossed), _raise_digits(page.chars), _read_symbols(page)]
            found = sorted(page.find_tables(LINES), key=lambda t: t.bbox[1])
            turned, unsafe = _take_turned(page, [_grid(t) for t in found])
            unknown = _mark_unread(page, found) or unsafe or any("\ufffd" in ln["text"] for ln in turned)
            if unknown:
                unread.append(n + 1)
            plain = set(re.findall(r"[^\W_]+", _plain_text(pypdf_pages[n])))
            _add_blanks(page, plain)
            tables, words = [], page.extract_words()
            for t in found:
                raw = t.extract()
                here = [ln for ln in turned if ln["cell"] and found[ln["cell"][0]] is t]
                for ln in here:
                    _, i, k = ln["cell"]
                    raw[i][k] = f"{raw[i][k] or ''}\n{ln['text']}".strip()
                back = any(ln["angle"] == 270 for ln in here if ln["cell"][1] == 0)
                clean = _table_rows(raw, t, back=back)
                rows = clean.rows
                if len(rows) < 2 or len(rows[0]) < 2:
                    continue  # a single ruled box (callout) is running text
                if any(t.bbox[1] < (w["top"] + w["bottom"]) / 2 < t.bbox[3] and (w["x0"] > t.bbox[2] or w["x1"] < t.bbox[0]) for w in words):
                    continue  # text beside the boxes (only the label column is ruled): as a table that text would be lost
                turned = [ln for ln in turned if ln not in here]
                tables.append((t, raw, clean, [_look(page, t.rows[i]) for i in clean.used[:2]]))
            if not tables:
                runs = _column_runs(page)
                own = unknown or any(marked_up) or most or _has_form_text(page) or len(letters) > angles[0] or any(c["adv"] < 0 for c in letters)  # what pypdf does not know or leaves out
                text = _columns_text(page, runs) if runs else _band_text(page, 0, page.height, known=plain) if own else _whole_words(pypdf_pages[n], page, plain)
                out.append(text)
                aside.append(turned)
                prev = None
                continue
            parts: list[str] = []
            top, edge = 0.0, EDGE * page.height
            for k, (t, raw, clean, looks) in enumerate(tables):
                bbox, rows = t.bbox, clean.rows
                above = _band_text(page, top, bbox[1])
                if above.strip():
                    parts.append(above)
                marked = _differ(*looks, len(rows[0]) == 2)
                bare = _table_rows(raw, t, head=False)
                if k or len([ln for ln in above.splitlines() if ln.strip()]) > 1 and any(edge < w["top"] < bbox[1] for w in words):
                    prev = None  # not the first thing on the page: a table of its own
                if prev and prev["head"] and rows[:len(prev["head"])] == prev["head"] and _same_columns(clean.cols, prev["cols"]):
                    h, header = len(prev["head"]), prev["header"]  # goes on below its repeated header
                elif prev and _same_columns(bare.cols, prev["cols"]) and (not prev["marked"] or _differ(looks[0], prev["look"], len(rows[0]) == 2)):
                    h, header, clean = 0, prev["header"], bare  # goes on without one
                else:
                    h = _header_rows(rows, marked, clean.deep)
                    if prev and prev["header"] and h and not marked:  # the rest of that table in other columns, or one of its own?
                        h, bare = 0, bare._replace(unsure=True)
                    header = rows[0] if h == 1 else [] if h == 0 else [_join_cell(a, b) if a != b else a for a, b in zip(rows[0], rows[1])]
                    prev = {"head": rows[:h], "look": looks[0], "marked": marked}
                    clean = clean if h else bare
                if clean.unsure and (not unsure or unsure[-1] != n + 1):
                    unsure.append(n + 1)
                prev |= {"header": header, "cols": clean.cols}
                if len(clean.rows) > h:
                    parts += _labelled(header, clean.rows[h:], clean.wide[h:], clean.labels if h else [])
                top = bbox[3]
            below = _band_text(page, top, page.height)
            if below.strip():
                parts.append(below)
                if any(top < w["top"] < page.height - edge for w in words):  # not only a footer
                    prev = None  # running text after the table: the next page's table is a new one
            out.append("\n".join(parts))
            aside.append(turned)
    return [re.sub("\ufffd(?: ?\ufffd)+", "\ufffd", t) for t in _with_turned(out, aside)]


def _has_form_text(page: Any) -> bool:
    """Is there text in a form object (footers, drawings, placed pages)? pypdf's layout mode skips those without notice.
    shortcut: text cut off by the box of its form is read too; pdfminer gives that box wrong, and no visible text may get lost."""
    from pdfminer.layout import LTChar, LTFigure

    todo = [o for o in page.layout if isinstance(o, LTFigure)]
    while todo:
        for o in todo.pop():
            if isinstance(o, LTFigure):
                todo.append(o)
            elif isinstance(o, LTChar) and o.get_text().strip():
                return True
    return False


def _plain_text(pypdf_page: Any) -> str:
    try:
        return pypdf_page.extract_text() or ""
    except Exception:  # damaged page content: this text only helps to choose between readings
        return ""


def _all_text(pypdf_page: Any) -> str:
    """Page without pdfplumber: the layout text, below it the lines only the plain text has (form objects, see _has_form_text)."""
    text = _pdf_page_text(pypdf_page)
    have = re.sub(r"\W+", "", text)
    more = [ln for ln in _plain_text(pypdf_page).splitlines() if any(w not in have for w in re.findall(r"[^\W_]+", ln))]
    return "\n".join([text, "", *more]) if more else text


def _whole_words(pypdf_page: Any, page: Any, plain: set[str]) -> str:
    """Page without tables or columns: pypdf's layout text can tear words apart ("Betriebsst örung"), pdfplumber's words can
    on other fonts. The text with fewer words that the plain extraction does not know wins; a tie keeps pypdf."""
    texts = [_pdf_page_text(pypdf_page), _band_text(page, 0, page.height)]
    return min((t for t in texts if t.strip()), default="", key=lambda t: sum(w not in plain for w in re.findall(r"[^\W_]{2,}", t)))


def _lines(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    lines: list[list[dict[str, Any]]] = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= 3:
            lines[-1].append(w)
        else:
            lines.append([w])
    return lines


def _column_runs(page: Any) -> list[tuple[float, float, float]]:
    """Two-column regions (class: two-column pages whose lines run into each other in the layout text) → [(top, bottom,
    gutter x)]: ≥ 6 consecutive lines that leave a common vertical gap ≥ 8 pt free in the middle 30–70 % of the page,
    each side carrying text in ≥ half of the lines with ≥ 3 words per line (prose; the columns' lines need not be at the
    same height). Borderless tables have short cells and stay with the layout path."""
    width = float(page.width)
    grid = [x for x in range(int(0.3 * width), int(0.7 * width), 2)]
    runs: list[tuple[float, float, float]] = []
    cur: list[list[dict[str, Any]]] = []
    free: set[int] = set()

    def close() -> None:
        # a header or footer line at one side is no column text: cut off where its distance is a paragraph gap
        tops = [ln[0]["top"] for ln in cur]
        gaps = [b - a for a, b in zip(tops, tops[1:])]
        if len(gaps) >= 6:
            wide = 1.5 * sorted(gaps)[len(gaps) // 2]
            if gaps[-1] > wide:
                cur.pop()
            if gaps[0] > wide:
                cur.pop(0)
        if len(cur) < 6 or not free:
            return
        xs = sorted(free)
        best, start = (0, 0), xs[0]
        for a, b in zip(xs, xs[1:] + [None]):
            if b != a + 2:
                if a - start > best[1] - best[0]:
                    best = (start, a)
                start = b if b is not None else a
        if best[1] - best[0] < 8:
            return
        g = (best[0] + best[1]) / 2
        left = [sum(1 for w in ln if w["x1"] <= g) for ln in cur]
        right = [sum(1 for w in ln if w["x0"] >= g) for ln in cur]
        l_lines, r_lines = [a for a in left if a], [b for b in right if b]
        if len(l_lines) >= 0.5 * len(cur) and len(r_lines) >= 0.5 * len(cur) and \
                sum(l_lines) / len(l_lines) >= 3 and sum(r_lines) / len(r_lines) >= 3:
            runs.append((min(w["top"] for w in cur[0]) - 1, max(w["bottom"] for w in cur[-1]) + 1, g))

    last_free: set[int] = set()
    for ln in _lines(page.extract_words()):
        line_free = {x for x in grid if not any(w["x0"] - 4 < x < w["x1"] + 4 for w in ln)}
        if cur and free & line_free:
            cur.append(ln)
            free &= line_free
        else:
            close()
            # the previous line may open the next region (a column heading line right after full-width text)
            cur, free = ([cur[-1], ln], last_free & line_free) if cur and last_free & line_free else ([ln], line_free)
        last_free = line_free
    close()
    return runs


def _columns_text(page: Any, runs: list[tuple[float, float, float]]) -> str:
    """Page with two-column regions: full-width text above/between/below, each region left column then right column."""
    parts: list[str] = []
    top = 0.0
    for r_top, r_bottom, g in runs:
        for t in (_band_text(page, top, r_top), _band_text(page, r_top, r_bottom, 0, g), _band_text(page, r_top, r_bottom, g, None)):
            if t.strip():
                parts.append(t)
        top = r_bottom
    rest = _band_text(page, top, page.height)
    if rest.strip():
        parts.append(rest)
    return "\n\n".join(parts)


def _add_blanks(page: Any, plain: set[str]) -> None:
    """Some files (LaTeX) have gaps and no blank characters between words, in small print below the usual 3 pt. A word the plain
    extraction does not know gets blanks at its wide gaps if that leaves fewer letters in unknown words (a single letter or digit
    counts as unknown). Wide: near the widest gap of this word, so the gaps between the letters of spaced print are none."""
    def strange(text: str) -> int:
        return sum(len(w) for w in re.findall(r"[^\W_]+", text) if len(w) < 2 or w not in plain)

    blanks: list[dict[str, Any]] = []
    for w in page.extract_words(return_chars=True):
        if not strange(w["text"]):
            continue
        pairs = list(zip(w["chars"], w["chars"][1:]))
        wide = max((b["x0"] - a["x1"] for a, b in pairs), default=0.0)
        new = [(a, b) for a, b in pairs if b["x0"] - a["x1"] >= max(0.15 * b["size"], 0.7 * wide)]
        ends = {id(a) for a, _ in new}
        if new and strange("".join(c["text"] + " " * (id(c) in ends) for c in w["chars"])) < strange(w["text"]):
            blanks += [{**a, "text": " ", "x0": a["x1"], "x1": b["x0"], "width": b["x0"] - a["x1"]} for a, b in new]
    if blanks:
        page.objects["char"] = page.chars + blanks


def _small_gaps(lines: list[list[dict[str, Any]]], band: Any, known: set[str]) -> list[list[dict[str, Any]]]:
    """In large spaced print the gap between letters is above the usual 3 pt. Each line takes the words at gaps from 0.15 × font size on if
    fewer of them are not `known`."""
    fine: dict[int, list[dict[str, Any]]] = {}
    for w in band.extract_words(x_tolerance_ratio=0.15):
        fine.setdefault(round(w["top"]), []).append(w)

    def strange(ws: list[dict[str, Any]]) -> int:
        return sum(p not in known for w in ws for p in re.findall(r"[^\W_]+", w["text"]))

    letters = lambda ws: sorted("".join(w["text"] for w in ws))  # noqa: E731
    out = []
    for ln in lines:
        rows = {round(w["top"]) for w in ln}
        other = [w for k in range(min(rows) - 1, max(rows) + 2) for w in fine.get(k, ())]
        out.append(other if letters(other) == letters(ln) and strange(other) < strange(ln) else ln)
    return out


def _band_text(page: Any, top: float, bottom: float, left: float = 0.0, right: float | None = None, known: set[str] | None = None) -> str:
    """Text of a horizontal band as layout text for _layout_md: words placed at column x / median character width (a gap
    below 0.6 × font height is one space), lines by word top (± 3 pt), a blank line where the gap exceeds 1.5 × the usual
    line pitch (paragraph break), as in pypdf's layout mode."""
    if bottom - top < 1:
        return ""
    band = page.crop((left, max(0.0, top), page.width if right is None else right, min(page.height, bottom)))
    words = band.extract_words()
    if not words:
        return ""
    widths = sorted((c["x1"] - c["x0"]) for c in page.chars if c.get("text", " ").strip()) or [5.0]
    xd = max(widths[len(widths) // 2], 1.0)
    lines = _lines(words)
    if known is not None:
        lines = _small_gaps(lines, band, known)
    tops = [ln[0]["top"] for ln in lines]
    gaps = sorted(b - a for a, b in zip(tops, tops[1:]) if b - a > 0)
    pitch = gaps[len(gaps) // 2] if gaps else 12.0
    raw: list[str] = []
    for n, ln in enumerate(lines):
        if n and tops[n] - tops[n - 1] > 1.5 * pitch:
            raw.append("")
        text, last = "", None
        for w in sorted(ln, key=lambda w: w["x0"]):
            if last is not None and w["x0"] - last["x1"] < 0.6 * (w["bottom"] - w["top"]):
                text += " " + w["text"]  # word gap (larger fonts have wider spaces): one space, never a column gap
            else:
                col = round((w["x0"] - left) / xd)
                text = text.ljust(max(col, len(text) + 1) if text else col) + w["text"]
            last = w
        raw.append(text)
    return _layout_md("\n".join(raw))


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_text(p: Any) -> str:
    """Text of a paragraph element as Word shows it with all changes accepted, in one pass over its runs: python-docx leaves
    out inserted text and content controls."""
    run, link, odd = f"{W}r", f"{W}hyperlink", {f"{W}{t}" for t in ("ins", "sdt", "moveTo", "moveFrom")}
    if any(x.tag in odd or (x.tag == link and any(y.tag in odd for y in x)) for x in p):
        hidden = {f"{W}moveFrom", f"{W}txbxContent"}
        runs = [r for r in p.iter(run) if not any(a.tag in hidden for a in itertools.takewhile(lambda a: a is not p, r.iterancestors()))]
        return "".join("\t" if e.tag == f"{W}tab" else "\n" if e.tag == f"{W}br" else e.text or "" for r in runs for e in r if e.tag in (f"{W}t", f"{W}tab", f"{W}br"))
    parts = {f"{W}{t}" for t in ("br", "cr", "noBreakHyphen", "ptab", "t", "tab")}
    runs = (r for x in p for r in ((x,) if x.tag == run else x if x.tag == link else ()) if r.tag == run)
    return "".join(str(e) for r in runs for e in r if e.tag in parts)


def _docx_marks(root: Any, styles: _DocxStyles, struck: list[str]) -> None:
    """Raised digits become superscript characters, struck-out text goes to `struck`. shortcut: set on the text or by its character
    style, as Word does it; read paragraph styles too if one ever strikes out or raises whole paragraphs."""
    kept, last = f"{W}t", None
    texts = {f"{W}{t}" for t in ("br", "cr", "noBreakHyphen", "ptab", "t", "tab")}
    for r in list(root.iter(f"{W}r")):  # a list: struck-out text is taken out on the way
        look: dict[str, str] = {}
        rpr = r.find(f"{W}rPr")
        ref = None if rpr is None else rpr.find(f"{W}rStyle")
        style = None if ref is None else styles.by_id.get(ref.get(f"{W}val"))
        for _ in range(12):  # Word allows 11 levels of styles; one may be based on itself
            for x in () if rpr is None else rpr:
                look.setdefault(x.tag, x.get(f"{W}val", "1"))
            if style is None:
                break
            rpr, style = style.find(f"{W}rPr"), styles.by_id.get(style.basedOn_val)
        if any(look.get(f"{W}{t}", "0") not in ("0", "false", "off") for t in ("strike", "dstrike")):
            said = "".join((x.text or "") if x.tag == kept else " " for x in r if x.tag in texts)
            if last is not None and r.getprevious() is last:
                struck[-1] += said
            else:
                struck.append(said)
            last = r
            for x in [x for x in r if x.tag in texts or x.tag in (f"{W}footnoteReference", f"{W}endnoteReference")]:
                r.remove(x)
        elif look.get(f"{W}vertAlign") == "superscript":
            for x in r.findall(kept):
                x.text = (x.text or "").translate(RAISED)


class _DocxStyles:
    """Styles by id, read once: python-docx searches the whole style sheet for every paragraph and every basis of a style."""

    def __init__(self, doc: Any) -> None:
        self.sheet = doc.styles.element
        self.by_id: dict[str, Any] = {}
        self.default: dict[Any, Any] = {}
        self.chains: dict[str | None, list[Any]] = {}
        for s in self.sheet.style_lst:
            if s.styleId:
                self.by_id.setdefault(s.styleId, s)

    def get(self, style_id: str | None, kind: Any) -> Any:
        s = self.by_id.get(style_id)
        if s is not None and s.type == kind:
            return s
        if kind not in self.default:
            self.default[kind] = self.sheet.default_for(kind)
        return self.default[kind]

    def chain(self, p: Any) -> list[Any]:
        """The style of a paragraph and those it is based on."""
        from docx.enum.style import WD_STYLE_TYPE

        if p.style not in self.chains:
            out, s = [], self.get(p.style, WD_STYLE_TYPE.PARAGRAPH)
            while s is not None and s not in out and len(out) < 12:  # Word allows 11 levels; a style may be based on itself
                out.append(s)
                s = self.by_id.get(s.basedOn_val)
            self.chains[p.style] = out
        return self.chains[p.style]

    def name(self, p: Any) -> str:
        from docx.styles import BabelFish

        chain = self.chain(p)
        return BabelFish.internal2ui(chain[0].name_val or "") if chain else ""


def _docx_paragraph_line(p: Any, styles: _DocxStyles, numbers: _DocxNumbers) -> str:
    txt = _docx_text(p).strip()
    if not txt:
        numbers.count(p)  # Word numbers an empty or struck-out paragraph too: the ones below it keep their number
        return ""
    style = styles.name(p)
    if re.match(r"toc \d", style, re.I):
        return ""
    if style == "Title":
        return f"# {txt}"
    if style.startswith("Heading"):
        depth = int(re.sub(r"\D", "", style) or 1)
        number, mark = numbers.heading(p, depth), "#" * min(depth + 1, 6)
        return f"{mark} {txt}" if not number or re.match(r"§|\d+[.)\s]", txt) else f"{mark} {number} {txt}"
    numbers.count(p)
    ppr = [x.pPr for x in (p, *styles.chain(p)[:1]) if x.pPr is not None]
    if "List" in style or any(x.numPr is not None for x in ppr):  # bullet or number set by hand or by the style
        return f"- {txt}"
    return txt


def _docx_grid(table: Any) -> Any:
    """Rows as (cell element, columns it spans); a vertical merge names the cell it continues. One pass, not row.cells: that
    walks up the table for every merged cell and repeats a cell as often as the file says."""
    above: dict[int, Any] = {}  # grid column → the cell that a vertical merge continues
    for tr in table._tbl.tr_lst:
        col, row = tr.grid_before, []
        for tc in tr.tc_lst:
            if tc.vMerge != "continue" or col not in above:
                above[col] = tc
            row.append((above[col], min(max(tc.grid_span, 1), MAX_DOCX_COLUMNS)))
            col += tc.grid_span
        yield row


def _docx_rows(table: Any, budget: TextBudget) -> list[list[tuple[str, int]]]:
    """Rows as (text, columns it spans). Merged and nested cells repeat text, so the result is limited, not only the file."""
    from docx.table import _Cell

    texts: dict[Any, str] = {}
    rows = []
    for row in _docx_grid(table):
        for tc, _ in row:
            if tc not in texts:
                texts[tc] = _docx_cell_text(_Cell(tc, table), budget)
        budget.take(sum((len(texts[tc]) + 3) * span for tc, span in row))
        rows.append([(texts[tc], span) for tc, span in row])
    return rows


def _docx_cell_text(cell: Any, budget: TextBudget) -> str:
    """Paragraphs and nested tables of a cell in order (cell.text leaves nested tables out)."""
    from docx.table import Table

    return "\n".join("; ".join(" ".join(dict.fromkeys(t for t, _ in r)) for r in _docx_rows(x, budget)) if isinstance(x, Table) else _docx_text(x._p)
                     for x in cell.iter_inner_content())


def _docx_look(row: list[tuple[Any, int]]) -> tuple[list[bool | None], list[str]]:
    """What a table row looks like: bold or not per cell (None: empty), shading per cell."""
    from docx.text.run import Run

    cells = list(dict.fromkeys(tc for tc, _ in row))
    runs = [[Run(r, None) for r in tc.xpath("./w:p/w:r") if r.text.strip()] for tc in cells]
    return [all(r.bold for r in rs) if rs else None for rs in runs], [next(iter(tc.xpath("./w:tcPr/w:shd/@w:fill")), "") for tc in cells]


def _docx_header_marked(table: Any, styles: _DocxStyles, columns: int) -> bool:
    """The first row is set apart: repeated on every page, by the table style, or it looks different from the second one."""
    from docx.enum.style import WD_STYLE_TYPE

    tbl = table._tbl
    first, second = (_docx_look(r) for r in itertools.islice(_docx_grid(table), 2))
    if tbl.xpath("./w:tr[1]/w:trPr/w:tblHeader") or _differ(first, second, columns == 2):
        return True
    style = styles.get(next(iter(tbl.xpath("./w:tblPr/w:tblStyle/@w:val")), None), WD_STYLE_TYPE.TABLE)
    return style is not None and bool(style.xpath('./w:tblStylePr[@w:type="firstRow"]/*')) and tbl.xpath("./w:tblPr/w:tblLook/@w:firstRow") != ["0"]


def _docx_table(table: Any, styles: _DocxStyles, budget: TextBudget) -> tuple[list[list[str]], int]:
    """Rows of a DOCX table and how many of them are its header. Every value keeps its column:
    a cell merged over several columns stands in the first one (in the first row over all of them)."""
    rows: list[list[str]] = []
    for n, row in enumerate(_docx_rows(table, budget)):
        cells: list[str] = []
        for raw, span in row:
            text = re.sub(r"\s+", " ", raw).replace("|", "\\|").strip()
            cells += [text] * span if n == 0 else [text] + [""] * (span - 1)
        rows.append(cells)
    while len(rows) > 1 and len(rows[0]) > max(map(len, rows[1:])) and rows[0][-2:-1] == rows[0][-1:]:
        rows[0].pop()  # a first cell wider than the table makes no further columns
    columns = max(map(len, rows), default=0)
    keep = [k for k in range(columns) if any(k < len(r) and r[k] for r in rows)]
    rows = [[r[k] if k < len(r) else "" for k in keep] for r in rows if any(r)]
    return rows, _header_rows(rows, _docx_header_marked(table, styles, columns)) if len(rows) > 1 else 0


def _docx_table_lines(table: Any, styles: _DocxStyles, budget: TextBudget) -> list[str]:
    """DOCX table → Markdown table so the chunker can turn rows into self-contained statements."""
    rows, h = _docx_table(table, styles, budget)
    if not rows:
        return []
    if h == 0:
        return _md_table([], rows)
    return _md_table(rows[0] if h == 1 else [b if a == b or not a else f"{a} {b}" for a, b in zip(rows[0], rows[1])], rows[h:])


class _DocxNumbers:
    """Numbers Word shows before headings but does not store in their text ("2.1"): counted per list as Word does. A heading
    without a number below a numbered one gets that number: it stands in that section."""

    def __init__(self, doc: Any, styles: _DocxStyles) -> None:
        from docx.oxml.ns import qn

        self.qn, self.styles = qn, styles
        try:
            root = doc.part.numbering_part.element
        except (KeyError, NotImplementedError):  # no lists in this document
            root = None
        self.lists = {} if root is None else {a.get(qn("w:abstractNumId")): a for a in root.findall(qn("w:abstractNum"))}
        self.nums = {} if root is None else {n.get(qn("w:numId")): a.get(qn("w:val")) for n in root.findall(qn("w:num")) for a in n.findall(qn("w:abstractNumId"))}
        self.read: dict[str, tuple[dict[int, tuple[int, list[int], bool]], dict[str, int]]] = {}
        self.counts: dict[str, list[int]] = {}
        self.above: list[tuple[int, str]] = []  # (heading level, number) of the numbered headings the current place lies in
        self.last: list[int] = []

    def _place(self, p: Any) -> tuple[str, int] | None:
        """(list, level) of a paragraph: its own setting, else that of its style or the styles it is based on."""
        qn, num, level, style_id = self.qn, None, None, None
        for ppr, sid in [(p.pPr, None), *((s.pPr, s.styleId) for s in self.styles.chain(p))]:
            npr = ppr.numPr if ppr is not None else None
            if npr is None:
                continue
            ilvl, num_id = (None if x is None else x.get(qn("w:val")) for x in (npr.ilvl, npr.numId))
            if level is None and ilvl:
                level = int(ilvl)
            if num is None and num_id:
                num, style_id = num_id, sid
        if self.nums.get(num) not in self.lists:
            return None
        name = self.nums[num]
        if level is None:
            level = self._levels(name)[1].get(style_id, 0)
        return (name, level) if 0 <= level <= 8 else None  # Word has nine levels

    def _levels(self, name: str) -> tuple[dict[int, tuple[int, list[int], bool]], dict[str, int]]:
        """Of a list, read once: level → (first number, levels its number shows, decimal?), and style → level."""
        if name not in self.read:
            levels, by_style = {}, {}
            for lv in self.lists[name].findall(self.qn("w:lvl")):
                have = lambda tag, default: default if (e := lv.find(self.qn(tag))) is None else e.get(self.qn("w:val"))  # noqa: B023, E731
                n = int(lv.get(self.qn("w:ilvl")))
                levels[n] = int(have("w:start", "1")), [int(d) - 1 for d in re.findall(r"%(\d)", have("w:lvlText", "") or "")][:9], have("w:numFmt", "decimal") == "decimal"
                by_style.setdefault(have("w:pStyle", None), n)
            self.read[name] = levels, by_style
        return self.read[name]

    def heading(self, p: Any, depth: int) -> str:
        number = self.count(p)
        while self.above and self.above[-1][0] >= depth:
            self.above.pop()
        key = [int(n) for n in number.split(".") if n]
        if key <= self.last:  # none, or a second list that starts again at 1: not a number a reader could look up
            return self.above[-1][1] if self.above else ""
        self.last = key
        self.above.append((depth, number))
        return number

    def count(self, p: Any) -> str:
        """Counts a numbered paragraph and returns its number ("" = none); every one counts, headings or not."""
        place = self._place(p)
        if place is None:
            return ""
        name, level = place
        levels = self._levels(name)[0]
        start = [levels[n][0] if n in levels else 1 for n in range(level + 1)]
        have = self.counts.get(name, [])
        self.counts[name] = [*have[:level], *start[len(have):level], have[level] + 1 if len(have) > level else start[level]]
        used = levels[level][1] if level in levels else []
        if not used or any(n > level or (n in levels and not levels[n][2]) for n in used):
            return ""  # letters, roman numerals, bullets
        return ".".join(str(self.counts[name][n]) for n in used)


def _docx_blocks(parent: Any) -> Any:
    """Block elements in order, including those inside content controls (w:sdt), except an automatic table of contents."""
    for child in parent.iterchildren():
        if not child.tag.endswith("}sdt"):
            yield child
        elif not any(e.tag.endswith("}docPartGallery") and "Table of Contents" in e.values() for pr in child if pr.tag.endswith("}sdtPr") for e in pr.iter()):
            for content in (e for e in child.iterchildren() if e.tag.endswith("}sdtContent")):
                yield from _docx_blocks(content)


def _docx_place_notes(doc: Any, body: Any, styles: _DocxStyles, budget: TextBudget, struck: list[str]) -> dict[Any, list[str]]:
    """Footnotes and endnotes are parts of their own and often hold the exception to a rule. A note of one sentence goes into the
    sentence that carries its number. Longer ones and those of headings and header rows are returned by paragraph or table: they
    follow it as a line of their own that names what they belong to."""
    from docx.oxml import OxmlElement, parse_xml
    from docx.table import Table

    texts: dict[tuple[str, str], str] = {}
    marks: dict[Any, None] = {}  # paragraphs with a note, in order
    hidden = (f"{W}del", f"{W}moveFrom", f"{W}txbxContent")
    for kind in ("footnote", "endnote"):
        refs = [r for r in body.iter(f"{W}{kind}Reference") if not any(a.tag in hidden for a in r.iterancestors())]
        part = next((r.target_part for r in doc.part.rels.values() if not r.is_external and r.reltype.endswith(f"/{kind}s")), None)
        if part is None or not refs:
            continue
        marks |= {p: None for r in refs for p in itertools.islice(r.iterancestors(f"{W}p"), 1)}
        for n in parse_xml(part.blob).iter(f"{W}{kind}"):
            if n.get(f"{W}type") in (None, "normal"):
                _docx_marks(n, styles, struck)
                texts[f"{W}{kind}Reference", n.get(f"{W}id")] = " ".join(" ".join(_docx_text(p) for p in n.iter(f"{W}p")).split())
    below: dict[Any, list[str]] = {}
    headers: dict[Any, set[Any]] = {}  # header rows of the tables with notes
    for p in marks:
        table = next((a for a in reversed(list(p.iterancestors())) if a.tag == f"{W}tbl"), None)
        row = next(p.iterancestors(f"{W}tr"), None)
        if table is not None and table not in headers:
            count = _docx_table(Table(table, doc), styles, TextBudget())[1]
            headers[table] = set(itertools.islice((r for r in table.iter(f"{W}tr") if next(r.iterancestors(f"{W}tbl")) is table), count))
        header = table is not None and any(a in headers[table] for a in p.iterancestors(f"{W}tr"))
        whole = _docx_text(p).strip()
        heading = table is None and bool(re.match(r"Title|Heading", styles.name(p)) or len(whole) <= 200 and re.match(r"§\s*\d.{0,100}(?<![.!?;:])$|\d[^.!?;:]*(?:\.\d+)*[^.!?;:]*$", whole))
        subject = _docx_text(next(row.iter(f"{W}p"))).strip()[:60] if row is not None else ""
        items = [e for e in p.iter(f"{W}t", f"{W}tab", f"{W}footnoteReference", f"{W}endnoteReference") if not any(a.tag in hidden for a in e.iterancestors())]
        said, before = "", None
        for k, e in enumerate(items):
            if e.tag == f"{W}tab":
                said += " "
                continue
            if e.tag == f"{W}t":
                said, before = (said + (e.text or ""))[-400:], e if (e.text or "").strip() else before
                continue
            text = texts.get((e.tag, e.get(f"{W}id")))
            if not text:
                continue
            budget.take(len(text) + 200)
            rest = "".join(x.text or "" for x in itertools.takewhile(lambda x: x.tag in (f"{W}t", f"{W}tab"), items[k + 1 :]))
            fits = len((split_sentences(said) or [""])[-1]) + len((split_sentences(rest) or [""])[0]) + len(text) < 500  # one section holds 600
            if header or heading or not fits or len(split_sentences(text)) > 1:
                rule = (split_sentences(said) or [""])[-1].rstrip(" .!?;:")[-140:]
                about = ", ".join(dict.fromkeys(x for x in (subject, rule) if x))
                below.setdefault(p if table is None else table, []).append(f"Fußnote zu „{about}“: {text}" if about and not heading else f"Fußnote: {text}")
                continue
            t = OxmlElement("w:t")
            t.text = f" (Fußnote: {text.rstrip('.')})"
            after = next((x.text.strip() for x in items[k + 1 :] if x.tag == f"{W}t" and (x.text or "").strip()), "Danach")
            end = re.search(r"[.!?;:]+\s*$", before.text) if before is not None else None
            if end and (end[0][0] in ";:" or len(split_sentences(f"{said.rstrip()} {after.split()[0]}")) > len(split_sentences(said))):  # else the stop of "inkl." or "31."
                before.text, t.text = before.text[: end.start()], t.text + end[0]
            e.getparent().replace(e, t)
            said, before = (said + t.text)[-400:], t
    return below


def _docx_boxes(doc: Any, block: Any, budget: TextBudget) -> list[str]:
    """Text boxes anchored in a paragraph or table ("Wichtig: …"): a line of their own each below it, as they stand beside the text.
    Never a heading, whatever they begin with. Word stores a box twice, for old versions too (mc:Fallback)."""
    from docx.table import Table

    out = []
    for box in block.iter(f"{W}txbxContent"):
        above = list(itertools.takewhile(lambda a: a is not block, box.iterancestors()))
        copy = any(a.tag.endswith("}Fallback") and any(x.tag.endswith("}Choice") and next(x.iter(f"{W}txbxContent"), None) is not None for x in a.itersiblings(preceding=True)) for a in above)
        if copy or any(a.tag in (f"{W}del", f"{W}moveFrom", f"{W}txbxContent") for a in above):
            continue
        parts = []
        for x in _docx_blocks(box):
            if x.tag == f"{W}p":
                parts.append(_docx_text(x))
            elif x.tag == f"{W}tbl":
                parts += ["; ".join(dict.fromkeys(t for t, _ in r if t)) + "." for r in _docx_rows(Table(x, doc), budget)]
        text = " ".join(" ".join(parts).split())
        budget.take(len(text))
        if text:
            out += ["", f"Textfeld: {text}", ""]
    return out


def _docx_to_text(data: bytes, struck: list[str]) -> str:
    """Paragraphs and tables in document order, so a table stays under the heading it belongs to."""
    from docx import Document
    from docx.table import Table

    doc = Document(io.BytesIO(data))
    body = doc.element.body
    if sum(1 for _ in body.iter("{*}p")) > MAX_DOCX_PARAGRAPHS:
        raise ApiError(413, "DOCX_TOO_LARGE", "DOCX hat zu viele Absätze. Bitte das Dokument teilen.")
    lines: list[str] = []
    styles, budget = _DocxStyles(doc), TextBudget()
    numbers = _DocxNumbers(doc, styles)
    _docx_marks(body, styles, struck)
    notes = _docx_place_notes(doc, body, styles, budget, struck)
    for child in _docx_blocks(body):
        if child.tag.endswith("}p"):
            lines.append(_docx_paragraph_line(child, styles, numbers))
            lines += notes.get(child, []) + _docx_boxes(doc, child, budget)
        elif child.tag.endswith("}tbl"):
            lines.extend(_docx_table_lines(Table(child, doc), styles, budget))
            lines += ["", *notes.get(child, [])] if child in notes else []
            lines += _docx_boxes(doc, child, budget)
    return "\n".join(lines)
