"""Parsing and chunking: generated PDFs (layout tables, rows without blank lines), Markdown chunker, document names."""
from __future__ import annotations

import os
import time
import unittest
from unittest import mock

from helpers import ROOT, fresh_db, make_pdf, rag, decide, token
from engine.ingest.clean import clean_lines
from engine.ingest.chunk import split_document
from engine.ingest.parse import parse_document
from engine.search.lexical import _section_no


class Chunker(unittest.TestCase):
    def test_text_without_spaces_keeps_the_chunk_limit(self) -> None:  # audit 12: rfind −1 was taken as the cut
        _, chunks = rag.chunk_document("§ 1 Anhang\n" + "A1b2" * 500 + "\n")
        self.assertEqual("".join(c["content"] for c in chunks), "A1b2" * 500)
        self.assertLessEqual(max(len(c["content"]) for c in chunks), 600)

    def test_kpi_line_is_content(self) -> None:
        _, chunks = rag.chunk_document("§ 1 Ziele\nDie Wiederanlaufzeit beträgt\n2 Stunden\nfür kritische Systeme.\n")
        self.assertEqual(len(chunks), 1)
        self.assertIn("2 Stunden", chunks[0]["content"])

    def test_markdown_table_rows_become_statements(self) -> None:
        _, chunks = rag.chunk_document("## §2 Ziele\n| Tier | RTO |\n|---|---|\n| Tier 1 | 2 Stunden |\n| Tier 2 | 12 Stunden |\n")
        text = chunks[0]["content"]
        self.assertIn("Tier: Tier 1 | RTO: 2 Stunden", text)
        self.assertIn("Tier: Tier 2 | RTO: 12 Stunden", text)


    def test_headings_and_bullets(self) -> None:
        title, chunks = rag.chunk_document("# Titel\n## §1 Zweck\nDieser Text beschreibt den Zweck.\n## §2 Regeln\n- erste Regel\n- zweite Regel\n")
        self.assertEqual(title, "Titel")
        self.assertEqual([c["section"] for c in chunks], ["§1 Zweck", "§2 Regeln"])
        self.assertIn("erste Regel. zweite Regel.", chunks[1]["content"])

    def test_a_heading_without_text_is_kept(self) -> None:
        sections = lambda text: [(c["section"], c["content"]) for c in rag.chunk_document(text)[1]]  # noqa: E731
        ban = ("§2 USB-Sticks sind verboten", "USB-Sticks sind verboten")
        for text, kept in (("## 1 Zweck\nDiese Regel gilt.\n## 2 USB-Sticks sind verboten\n## 3 Ausweis\nBesucher tragen ihn.", [("§1 Zweck", "Diese Regel gilt."), ban, ("§3 Ausweis", "Besucher tragen ihn.")]),
                           ("§ 1 Zweck\nDiese Regel gilt.\n§ 2 USB-Sticks sind verboten\n", [("§1 Zweck", "Diese Regel gilt."), ban]),  # the last one
                           ("## 4 Zugriff\n## 4.1 Kennwort\nEs hat 14 Zeichen.", [("§4.1 Kennwort", "Es hat 14 Zeichen.")]),  # only the head of its parts
                           ("# Haus\n# Technik\n## Kennwort\nEs hat 14 Zeichen.", [("§2 Kennwort", "Es hat 14 Zeichen.")])):
            self.assertEqual(sections(text), kept)

    def test_numbered_lines_are_not_headings_in_paragraph_documents(self) -> None:
        _, chunks = rag.chunk_document("§ 1 Ablauf\nDie Schritte sind:\n1. Host Isolation\n2. Volatile Capture\n§ 2 Fristen\nInnerhalb von 4 Stunden.\n")
        self.assertEqual([c["section"] for c in chunks], ["§1 Ablauf", "§2 Fristen"])

    def test_a_section_with_a_letter_is_a_section_of_its_own(self) -> None:
        for mark in ("§ ", "## § ", "## "):
            _, chunks = rag.chunk_document(f"{mark}3 Meldung\nDie Leitstelle nimmt Meldungen an.\n{mark}3a Fristen\nMelden Sie binnen 4 Stunden.\n{mark}4 Ausweis\nEr ist zu tragen.\n")
            self.assertEqual([c["section"] for c in chunks], ["§3 Meldung", "§3a Fristen", "§4 Ausweis"])
        _, chunks = rag.chunk_document("§ 3 Meldung\nEs gilt die Frist nach\n§ 3a Abs. 1 dieser Richtlinie.\n")  # a citation
        self.assertEqual([c["section"] for c in chunks], ["§3 Meldung"])
        self.assertEqual(sorted(["§4 A", "§3a A", "§3 Z"], key=_section_no), ["§3 Z", "§3a A", "§4 A"])

    def test_chunking_is_deterministic(self) -> None:
        text = (ROOT / "dummy-data" / "comp_1_policy-samples" / "docs" / "Passwort_Richtlinie_v4.md").read_text(encoding="utf-8")
        self.assertEqual(rag.chunk_document(text), rag.chunk_document(text))

    def test_heading_with_closing_hashes_and_padding(self) -> None:
        title, chunks = rag.chunk_document("# Titel ##  \n## §1 Zweck  ##\nBackups laufen täglich.\n§ 2  Regeln \t\nBackups laufen täglich.\n## C#\nBackups laufen täglich.\n")
        self.assertEqual((title, [c["section"] for c in chunks]), ("Titel", ["§1 Zweck", "§2 Regeln", "§3 C"]))

    def test_long_runs_are_split_in_linear_time(self) -> None:
        run = " " * 50_000
        for text in (f"# a{run}b", f"# a{'#' * 50_000}b", f"§1 a{run}b", f"| a |\n|{run}x|", f"<p{run}x", "A. " * 50_000, f"{run}- x", f"§ {'1.' * 50_000}x",
                     "Inhalt\n" + f"Titel {'.' * 50_000} 1\n" * 3, "Inhalt\n" + f"T{'. ' * 50_000}x\n" * 3, f"Seite 1{run}von x", "§ 2\n" * 30_000,
                     "\n\f\n".join(f"Kopf {n}\nText {n * 7} x\nSeite {n}" for n in range(3000))):
            with self.subTest(text[:8]):
                started = time.monotonic()
                rag.chunk_document(parse_document("a.md", text.encode()))
                self.assertLess(time.monotonic() - started, 3)


class DocxLimits(unittest.TestCase):
    """Element limits and merged table cells."""

    @staticmethod
    def docx(body: str) -> bytes:
        import io
        import zipfile
        from docx import Document
        plain, out = io.BytesIO(), io.BytesIO()
        Document().save(plain)
        with zipfile.ZipFile(plain) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
            for n in src.namelist():
                dst.writestr(n, src.read(n).replace(b"<w:body>", b"<w:body>" + body.encode()) if n == "word/document.xml" else src.read(n))
        return out.getvalue()

    def test_text_boxes_are_read_once(self) -> None:
        p = lambda t: f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>"  # noqa: E731
        ns = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"'
        old = lambda t: f"<w:pict {ns}><v:textbox><w:txbxContent>{t}</w:txbxContent></v:textbox></w:pict>"  # noqa: E731
        new = lambda t: f"<mc:AlternateContent {ns}><mc:Choice Requires='wps'><w:drawing><wps:txbx><w:txbxContent>{t}</w:txbxContent></wps:txbx></w:drawing></mc:Choice><mc:Fallback>{old(t)}</mc:Fallback></mc:AlternateContent>"  # noqa: E731
        held = lambda b: f"<w:p><w:r><w:t>Tor zu.</w:t></w:r><w:r>{b}</w:r></w:p>"  # noqa: E731
        read = lambda body: [ln for ln in parse_document("a.docx", self.docx(body)).split("\n") if ln.strip()]  # noqa: E731
        inserted = '<w:p><w:ins w:id="1" w:author="x"><w:r><w:t>3 Hunde</w:t></w:r></w:ins></w:p>'
        self.assertEqual(read(held(new(inserted + p("sind verboten."))) + p("Ende.")), ["Tor zu.", "Textfeld: 3 Hunde sind verboten.", "Ende."])
        self.assertEqual(read(held(old(p("Alt.")))), ["Tor zu.", "Textfeld: Alt."])
        self.assertEqual(read(held(old(held(old(p("innen.")))))), ["Tor zu.", "Textfeld: Tor zu."])  # shortcut: a box inside a box is not read
        cell = lambda b: f"<w:tbl><w:tr><w:tc>{b}</w:tc></w:tr></w:tbl>"  # noqa: E731
        self.assertEqual(read(cell(held(new(p("Achtung."))))), ["| Tor zu. |", "Textfeld: Achtung."])
        self.assertIn("Textfeld: 5 Jahre.", read(held(new(cell(p("5 Jahre"))))))
        self.assertEqual(read(f'<w:p><w:del w:id="2" w:author="x"><w:r>{new(p("weg"))}</w:r></w:del><w:r><w:t>da</w:t></w:r></w:p>'), ["da"])

    def test_merged_cells_repeat_their_text(self) -> None:
        cell = lambda prop, text: f"<w:tc><w:tcPr>{prop}</w:tcPr><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"
        rows = [cell('<w:gridSpan w:val="400000000"/>', "breit"), cell('<w:vMerge w:val="restart"/>', "oben") + cell("", "b")]
        rows += [cell("<w:vMerge/>", "") + cell("", "c")] * 3000
        started = time.monotonic()
        lines = parse_document("a.docx", self.docx("<w:tbl>" + "".join(f"<w:tr>{r}</w:tr>" for r in rows) + "</w:tbl>")).split("\n")
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual([x for x in lines if x][:4], ["| breit oben | breit b |", "|---|---|", "| oben | c |", "| oben | c |"])

    def test_nested_content_is_limited(self) -> None:
        cell = lambda prop, inner: f"<w:tc><w:tcPr>{prop}</w:tcPr>{inner}</w:tc>"
        table = lambda rows: f"<w:tbl><w:tblPr/><w:tblGrid><w:gridCol/></w:tblGrid>{''.join(f'<w:tr>{r}</w:tr>' for r in rows)}</w:tbl>"
        many, nested = "<w:p/>" * 50_001, "<w:p><w:r><w:t>tief</w:t></w:r></w:p>"
        for _ in range(8):
            nested = table([cell('<w:gridSpan w:val="60"/><w:vMerge w:val="restart"/>', nested)] + [cell('<w:gridSpan w:val="60"/><w:vMerge/>', "<w:p/>")] * 30) + "<w:p/>"
        for name, body in (("control", f"<w:sdt><w:sdtContent>{many}</w:sdtContent></w:sdt>"), ("cell", table([cell("", many)])), ("nested", nested)):
            with self.subTest(name):
                started = time.monotonic()
                with self.assertRaises(rag.ApiError) as ctx:
                    parse_document("a.docx", self.docx(body))
                self.assertEqual(ctx.exception.status, 413)
                self.assertLess(time.monotonic() - started, 5)

    def test_styles_based_on_each_other(self) -> None:
        from docx import Document
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        import io
        doc, out = Document(), io.BytesIO()
        for a, b in (("L1", "L2"), ("L2", "L1")):
            doc.styles.element.append(parse_xml(f'<w:style {nsdecls("w")} w:type="paragraph" w:styleId="{a}"><w:name w:val="{a}"/><w:basedOn w:val="{b}"/></w:style>'))
        doc.element.body.insert(0, parse_xml(f'<w:p {nsdecls("w")}><w:pPr><w:pStyle w:val="L1"/><w:numPr><w:ilvl w:val="400000000"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>Text</w:t></w:r></w:p>'))
        doc.save(out)
        self.assertEqual(parse_document("a.docx", out.getvalue()).strip(), "- Text")

    def test_repeated_text_is_limited(self) -> None:
        cell = lambda prop, text: f"<w:tc><w:tcPr>{prop}</w:tcPr><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"
        long, row = "wort " * 20_000, "<w:tr>" + cell("<w:vMerge/>", "") + cell("", "c") + "</w:tr>"
        merged = "<w:tbl><w:tr>" + cell('<w:vMerge w:val="restart"/>', long) + cell("", "b") + "</w:tr>" + row * 200 + "</w:tbl>"
        with self.assertRaises(rag.ApiError) as ctx:  # small tables, many of them
            parse_document("a.docx", self.docx(merged * 5))
        self.assertEqual(ctx.exception.status, 413)
        for name, text in (("Kopfzeile", f"| {long} | b |\n|---|---|\n" + "| x | y |\n" * 1000), ("Titel", f"# T\n## {long}\n" + "Ein ganzer Satz. " * 50_000)):
            with self.subTest(name), self.assertRaises(rag.ApiError) as ctx:
                rag.chunk_document(parse_document("a.md", text.encode()))
            self.assertEqual(ctx.exception.status, 413)

    def test_joined_lines_take_linear_time(self) -> None:
        breaks = lambda n: self.docx("<w:p><w:r>" + "<w:t>ab</w:t><w:br/>" * n + "</w:r></w:p>")  # noqa: E731
        for name, data, n in (("a.docx", breaks, 100_000), ("a.md", lambda n: b"Wort\n" * n, 600_000),
                              ("a.md", lambda n: b"| a | b |\n|---|---|\n| x | y |\n" + b"| | b |\n" * n, 100_000)):
            with self.subTest(name):
                took = []
                for size in (n // 4, n):
                    file = data(size)
                    started = time.monotonic()
                    rag.chunk_document(parse_document(name, file))
                    took.append(time.monotonic() - started)
                self.assertLess(took[1], max(5, 6 * took[0]))  # four times the lines, not sixteen times the time; a slow machine needs more than 5 s

    def test_upload_is_read_with_limits(self) -> None:
        from unittest import mock
        from engine.ingest import isolated
        data = "# Titel\n\n## §1 Lärm\nÄrger mit den Nachbarn vermeiden.\n".encode()
        self.assertEqual(rag.parse_upload("-ä b.md", data), split_document(parse_document("a.md", data)))
        with self.assertRaises(rag.ApiError) as ctx:
            rag.parse_upload("a.docx", b"kein Archiv")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (422, "DOCX_UNREADABLE"))
        big = b"| a | b |\n|---|---|\n" + b"| x | b |\n\n" * 700_000
        for limit, value in (("CPU_SECONDS", 1), ("MEMORY_MB", 60)):
            with self.subTest(limit), mock.patch.object(isolated, limit, value), self.assertRaises(rag.ApiError) as ctx:
                rag.parse_upload("a.md", big)
            self.assertEqual((ctx.exception.status, ctx.exception.code), (413, "TOO_COMPLEX"))

    def test_sections_are_made_within_the_same_limits(self) -> None:
        from unittest import mock
        from engine.ingest import isolated
        fresh_db([])
        long = "## §1 Lärm\n" + "Ein ganzer Satz mit Wort. " * 200_000
        with mock.patch.object(isolated, "CPU_SECONDS", 1):  # reading it takes far less, splitting it more
            for way in (lambda: rag.parse_upload("a.md", long.encode()), lambda: rag.stage_document(token("L2"), doc_name="a.md", text=long)):
                with self.assertRaises(rag.ApiError) as ctx:
                    way()
                self.assertEqual((ctx.exception.status, ctx.exception.code), (413, "TOO_COMPLEX"))

    def test_long_text_gives_the_same_sections_as_short(self) -> None:
        from unittest import mock
        from engine.ingest import isolated
        text = "Entwurf\n# Hausordnung\n" + "".join(f"## §{n} Regel {n}\nDie Ruhezeit {n} beginnt um 22 Uhr.\n" for n in range(1, 1500))
        direct = isolated.split_text(text)
        self.assertEqual((direct.title, len(direct.chunks), direct.total, direct.start[:7]), ("Hausordnung", 1000, 1499, "Entwurf"))
        self.assertEqual(direct.chunks, rag.chunk_document(text)[1][:1000])
        with mock.patch.object(isolated, "DIRECT_CHARS", 0):
            self.assertEqual(isolated.split_text(text), direct)

    def test_interrupted_reading_is_no_fault_of_the_file(self) -> None:
        import signal
        from unittest import mock
        for code, status in ((-signal.SIGKILL, 503), (-signal.SIGTERM, 503), (1, 503), (3, 413), (-signal.SIGXCPU, 413), (-signal.SIGSEGV, 413)):
            with self.subTest(code), mock.patch("engine.ingest.isolated._read", return_value=(code, b"")), self.assertRaises(rag.ApiError) as ctx:
                rag.parse_upload("a.md", b"x")
            self.assertEqual(ctx.exception.status, status)

    def test_stopping_the_engine_ends_reading(self) -> None:
        import signal
        import subprocess
        import sys
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        reader = "import engine.ingest.parse as p, runpy, sys, time; p.parse_document = lambda *a: time.sleep(60); sys.argv = ['x', 'x.md', '60', '2048', sys.argv[1]]; runpy.run_module('engine.ingest.__main__', run_name='__main__')"
        engine = f"""import subprocess, sys, threading, time
import engine.api as api, engine.ingest.isolated as i, uvicorn
start = subprocess.Popen
i.subprocess.Popen = lambda cmd, **kw: start([sys.executable, "-B", "-c", {reader!r}, cmd[-1]], **kw)
def read():
    try: i.parse_upload("a.md", b"x")
    except api.rag.ApiError as e: print(e.status, flush=True)
t = threading.Thread(target=read); t.start()
while not i.READERS: time.sleep(0.01)
print(next(iter(i.READERS)).pid, flush=True)
if sys.argv[1] == "stop":
    api.Server(uvicorn.Config(api.app)).handle_exit(15, None); t.join()
else: time.sleep(60)
"""
        for way in ("stop", "kill"):  # a signal that uvicorn handles, and an engine that is gone at once
            with self.subTest(way), subprocess.Popen([sys.executable, "-B", "-c", engine, way], stdout=subprocess.PIPE, text=True, cwd=root) as run:
                pid = int(run.stdout.readline())
                if way == "kill":
                    run.send_signal(signal.SIGKILL)
                else:
                    self.assertEqual(run.stdout.readline(), "503\n")
                run.wait(10)
                for _ in range(100):
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.05)
                else:
                    os.kill(pid, signal.SIGKILL)
                    self.fail("the reader is still running")

    def test_a_second_signal_does_not_stop_the_stopping(self) -> None:
        """Ctrl-C reaches the engine twice (terminal and `npm run serve`): the handler can be interrupted by itself at any line."""
        import sys
        import threading
        from unittest import mock
        from engine.ingest import isolated

        def again(*_: object) -> object:  # not traced itself
            isolated.stop_reading()
            return again

        def interrupted() -> None:
            sys.settrace(again)
            isolated.stop_reading()
            sys.settrace(None)
        with mock.patch.object(isolated, "STOPPING", type(isolated.STOPPING)()):
            t = threading.Thread(target=interrupted, daemon=True)
            t.start()
            t.join(5)
            self.assertFalse(t.is_alive(), "waits for itself")

    def test_reading_waits_for_a_free_place_only_for_a_while(self) -> None:
        import threading
        from unittest import mock
        from engine.ingest import isolated
        with mock.patch.object(isolated, "SLOTS", threading.BoundedSemaphore(1)) as slots, mock.patch.object(isolated, "SLOT_SECONDS", 0.01):
            with slots, self.assertRaises(rag.ApiError) as ctx:
                rag.parse_upload("a.md", b"x")
            self.assertEqual((ctx.exception.status, ctx.exception.code), (503, "READING_BUSY"))
            self.assertEqual(rag.parse_upload("a.md", b"x").start, "x")  # the place is free again

    def test_unexpected_error_in_the_reader_is_the_file(self) -> None:
        import subprocess
        import sys
        code = ("import runpy, sys, engine.ingest.parse as p\n"
                "def broken(*a): raise {}\n"
                "p.parse_document = broken; sys.argv = ['x', 'x.md', '60', '2048', str(__import__('os').getppid())]\n"
                "runpy.run_module('engine.ingest.__main__', run_name='__main__')")
        for error, status, reply in (("RecursionError()", 0, b'{"error": [422, "UNREADABLE"'), ("MemoryError()", 1, b"")):
            with self.subTest(error):
                run = subprocess.run([sys.executable, "-B", "-c", code.format(error)], input=b"x", capture_output=True, cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
                self.assertEqual((run.returncode, run.stdout[: len(reply) or None]), (status, reply))

    def test_expanding_characters_and_spaces(self) -> None:
        with self.assertRaises(rag.ApiError) as ctx:
            rag.chunk_document("\ufdfa" * 5_000_000)
        self.assertEqual(ctx.exception.status, 413)
        started = time.monotonic()
        rag.chunk_document(f"| a |\n|---|\n| a{' ' * 60_000}b |")
        self.assertLess(time.monotonic() - started, 3)

    def test_many_styles_and_short_lines(self) -> None:
        from docx import Document
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        import io
        doc, out = Document(), io.BytesIO()
        for n in range(6000):
            doc.styles.element.append(parse_xml(f'<w:style {nsdecls("w")} w:type="paragraph" w:styleId="S{n}"><w:name w:val="heading {n % 9 + 1}"/></w:style>'))
            doc.element.body.insert(n, parse_xml(f'<w:p {nsdecls("w")}><w:pPr><w:pStyle w:val="S{n}"/></w:pPr><w:r><w:t>Titel</w:t></w:r></w:p>'))
        doc.save(out)
        for name, data in (("a.docx", out.getvalue()), ("a.md", b"Wort\n" * 60_000)):
            with self.subTest(name):
                started = time.monotonic()
                text = parse_document(name, data)
                rag.chunk_document(text)
                self.assertLess(time.monotonic() - started, 3)
                self.assertTrue(text.startswith("## Titel" if name == "a.docx" else "Wort"))

    def test_too_many_elements_are_refused(self) -> None:
        for body in ("<w:p/>" * 3_100_000, "<w:p/>" * 50_001):
            with self.assertRaises(rag.ApiError) as ctx:
                parse_document("a.docx", self.docx(body))
            self.assertEqual(ctx.exception.code, "DOCX_TOO_LARGE")


class PdfLayoutTables(unittest.TestCase):
    """PDFs generated here (not from the corpus): aligned tables become row statements; running text with multiple spaces
    never becomes a table, and no value may land in another column."""

    def test_wide_courier_table_with_wrapped_cells(self) -> None:
        pdf = make_pdf([[(50, "Section 1 Backup Targets")], [],
                         [(50, "System"), (200, "Restore Time"), (330, "Data Loss"), (450, "Owner")], [],
                         [(50, "Payroll"), (200, "4 Stunden"), (330, "30 Minuten"), (450, "Finance Lead")], [(50, "database"), (450, "Team")], [],
                         [(50, "Web Shop"), (200, "8 Stunden"), (330, "1 Stunde"), (450, "IT Ops")], [],
                         [(50, "Plain text follows here as a normal paragraph line.")]])
        _, chunks = rag.chunk_document(rag.parse_document("t.pdf", pdf))
        text = " ".join(c["content"] for c in chunks)
        self.assertIn("System: Payroll database | Restore Time: 4 Stunden | Data Loss: 30 Minuten | Owner: Finance Lead Team", text)
        self.assertIn("System: Web Shop | Restore Time: 8 Stunden | Data Loss: 1 Stunde | Owner: IT Ops", text)

    ROWS = [[(50, "Geraet"), (200, "Pruefintervall"), (350, "Verantwortlich")],
            [(50, "Kran 3"), (200, "6 Monate"), (350, "Hallenmeister")],
            [(50, "Gabelstapler"), (200, "12 Monate"), (350, "Fuhrparkleitung")], [(50, "und Anhaenger"), (350, "Nord")],
            [(50, "Hebebuehne"), (200, "3 Monate"), (350, "Werkstatt")]]

    def test_rows_without_blank_lines_are_split_by_first_column(self) -> None:
        # Word export pattern: no blank line between rows; wrapped cells (lower-case continuation line) stay in their row
        tight = make_pdf(self.ROWS)
        spaced = make_pdf([self.ROWS[0], [], self.ROWS[1], [], self.ROWS[2], self.ROWS[3], [], self.ROWS[4]])
        header_apart = make_pdf([self.ROWS[0], []] + self.ROWS[1:])
        for pdf in (tight, spaced, header_apart):
            _, chunks = rag.chunk_document(rag.parse_document("t.pdf", pdf))
            text = " ".join(c["content"] for c in chunks)
            self.assertIn("Geraet: Kran 3 | Pruefintervall: 6 Monate | Verantwortlich: Hallenmeister.", text)
            self.assertIn("Geraet: Gabelstapler und Anhaenger | Pruefintervall: 12 Monate | Verantwortlich: Fuhrparkleitung Nord.", text)
            self.assertIn("Geraet: Hebebuehne | Pruefintervall: 3 Monate | Verantwortlich: Werkstatt.", text)

    def test_uncertain_row_boundary_falls_back_to_text(self) -> None:
        # a capitalised partial line could be a new row with an empty cell or a wrapped first cell → running text
        partial = make_pdf(self.ROWS[:3] + [[(50, "Leiter"), (350, "Nord")]] + self.ROWS[4:])
        # a second number under a cell that already has one is a merged row, never one wrapped cell
        merged = make_pdf(self.ROWS[:2] + [[(50, "im Lager"), (200, "9 Monate"), (350, "Lager")]] + self.ROWS[2:])
        for pdf in (partial, merged):
            raw = rag.parse_document("t.pdf", pdf)
            self.assertNotIn("|", raw)
            self.assertIn("Kran 3 6 Monate Hallenmeister", raw)

    def test_justified_prose_is_not_a_table(self) -> None:
        pdf = make_pdf([[(50, "Section 2 Rules")], [],
                         [(50, "Die   Richtlinie   gilt   fuer   alle   Mitarbeitenden   und   Dienstleister.")],
                         [(50, "Ausnahmen   beduerfen   der   schriftlichen   Freigabe   durch   den   CISO.")], [],
                         [(50, "Passwoerter   muessen   mindestens   14   Zeichen   lang   sein   und   werden")],
                         [(50, "nicht   periodisch   gewechselt,   ausser   bei   Verdacht.")], [],
                         [(50, "Klasse"), (140, "Frist"), (210, "Verantwortlich")], [],
                         [(50, "Hoch"), (140, "2 Tage"), (210, "CISO")], [],
                         [(50, "Niedrig"), (140, "10 Tage"), (210, "Fachbereich")]], font="Helvetica")
        raw = rag.parse_document("t.pdf", pdf)
        self.assertIn("Die Richtlinie gilt fuer alle Mitarbeitenden und Dienstleister.", raw)
        self.assertIn("Passwoerter muessen mindestens 14 Zeichen lang sein und werden", raw)
        table_lines = [ln for ln in raw.splitlines() if ln.startswith("|") and "---" not in ln]
        self.assertEqual(table_lines, ["| Klasse | Frist | Verantwortlich |", "| Hoch | 2 Tage | CISO |", "| Niedrig | 10 Tage | Fachbereich |"])

    def test_misaligned_rows_fall_back_to_text(self) -> None:
        pdf = make_pdf([[(50, "Alpha"), (200, "Beta"), (350, "Gamma")], [],
                         [(50, "eins"), (120, "zwei drei vier fuenf sechs"), (350, "sieben")], [],
                         [(50, "acht"), (200, "neun"), (350, "zehn")]])
        raw = rag.parse_document("t.pdf", pdf)
        self.assertNotIn("|", raw)  # one row cannot be assigned safely → the whole block stays running text
        self.assertIn("eins zwei drei vier fuenf sechs sieben", raw)


    def test_centred_columns_within_tolerance(self) -> None:
        # pattern of the corpus risk matrix: header cells centred, drifting up to 6 characters from the row cells
        pdf = make_pdf([[(60, "Matrix"), (200, "Gering"), (330, "Mittel"), (460, "Hoch")],
                         [(60, "Wahrsch."), (180, "(kaum spuerbar)"), (318, "(Stoerfaktor)"), (430, "(Geschaeftskritisch)")], [],
                         [(60, "Selten"), (200, "1 (Gering)"), (330, "2 (Gering)"), (460, "3 (Gering)")], [],
                         [(60, "Haeufig"), (200, "4 (Moderat)"), (330, "8 (Kritisch)"), (460, "12 (Kritisch)")]])
        raw = rag.parse_document("t.pdf", pdf)
        self.assertIn("| Matrix Wahrsch. | Gering (kaum spuerbar) | Mittel (Stoerfaktor) | Hoch (Geschaeftskritisch) |", raw)
        self.assertIn("| Haeufig | 4 (Moderat) | 8 (Kritisch) | 12 (Kritisch) |", raw)

    def test_kpi_box_values_under_labels(self) -> None:
        pdf = make_pdf([[(80, "2 Stunden"), (270, "250.000 EUR"), (460, "6 Monate")], [(60, "ZIEL-RTO TIER 1"), (260, "SCHADEN / TAG"), (450, "REVISION")], [],
                         [(50, "Fliesstext danach.")]])
        _, chunks = rag.chunk_document(rag.parse_document("t.pdf", pdf))
        self.assertIn("ZIEL-RTO TIER 1: 2 Stunden | SCHADEN / TAG: 250.000 EUR | REVISION: 6 Monate", chunks[0]["content"])
        shifted = make_pdf([[(80, "2 Stunden"), (380, "250.000 EUR"), (460, "6 Monate")], [(60, "ZIEL-RTO TIER 1"), (260, "SCHADEN / TAG"), (450, "REVISION")]])
        self.assertNotIn("|", rag.parse_document("t.pdf", shifted))  # a value not under its label → running text


def ruled_pdf(story_of) -> bytes:
    """Realistically typeset PDF via reportlab (dev dependency, engine/requirements-dev.txt): story_of(styles) → flowables."""
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4).build(story_of(getSampleStyleSheet()))
    return buf.getvalue()


def scanned_pdf(*pages: str) -> bytes:
    """One page per entry: "" is a scan, "+…" a scan with that text on it, anything else a page of text."""
    import io
    from PIL import Image
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4)
    for page in pages:
        if page[:1] in ("", "+"):
            c.drawImage(ImageReader(Image.new("L", (60, 85), 200)), 0, 0, *A4)
        for n, line in enumerate(page.lstrip("+").split("\n")):
            c.drawString(60, 760 - 16 * n, line)
        c.showPage()
    c.save()
    return buf.getvalue()


class ScannedPages(unittest.TestCase):
    RULE = "1 Zutritt\nBesucher tragen im gesamten Betrieb einen Ausweis und werden begleitet."
    OCR = "+2 Schluessel\n" + "Schluessel werden nur gegen Unterschrift ausgegeben und jeden Abend zurueckgegeben.\n" * 2

    def test_pages_that_are_pictures_are_named(self) -> None:
        fresh_db([])
        split = rag.parse_upload("Haus.pdf", scanned_pdf(self.RULE, "", "+Seite 3", self.OCR, " "))
        self.assertEqual(split.scans, [2, 3])  # a scan with a text layer was read, a blank page holds nothing
        self.assertIn("Unterschrift", " ".join(c["content"] for c in split.chunks))
        out = rag.stage_document(token("L2"), doc_name="Haus.pdf", text=split, min_role="L1")
        self.assertEqual(out["diff"]["scannedPages"], [2, 3])
        self.assertIn("Seite 2, 3", rag.read_db()["audit_logs"][-1]["detail"])
        self.assertNotIn("scannedPages", rag.stage_document(token("L2"), doc_name="Hof.pdf", text=rag.parse_upload("Hof.pdf", scanned_pdf(self.RULE)), min_role="L1")["diff"])

    def test_a_document_of_pictures_only_says_what_to_do(self) -> None:
        fresh_db([])
        with self.assertRaises(rag.ApiError) as ctx:
            rag.stage_document(token("L2"), doc_name="Scan.pdf", text=rag.parse_upload("Scan.pdf", scanned_pdf("", "")), min_role="L1")
        self.assertEqual(ctx.exception.code, "EMPTY_DOCUMENT")
        self.assertIn("OCR", ctx.exception.error)


class RaisedAndStruckText(unittest.TestCase):
    """A raised digit never joins the number before it, struck-out text is left out and named."""

    @staticmethod
    def word(*parts: tuple[str, str], table: bool = False) -> rag.Split:
        import io
        from docx import Document

        doc = Document()
        doc.styles.add_style("Weg", 2).font.strike = True
        p = doc.add_table(1, 2).rows[0].cells[1].paragraphs[0] if table else doc.add_paragraph()
        for text, look in parts:
            run = p.add_run(text)
            if look == "style":
                run.style = "Weg"
            elif look:
                setattr(run.font, look, True)
        buf = io.BytesIO()
        doc.save(buf)
        return rag.parse_upload("a.docx", buf.getvalue())

    def test_unicode(self) -> None:
        for raw, stored in (("Höchstens 10⁶ Einträge.", "Höchstens 10^6 Einträge."), ("Binnen 24¹ Stunden.", "Binnen 24 Stunden^1."),
                            ("Unter 10⁻³ Fehler.", "Unter 10^−3 Fehler."), ("Binnen 1½ Stunden.", "Binnen 1,5 Stunden."), ("Ab 20 m² und 3km³.", "Ab 20 m2 und 3km3."),
                            ("Schritt 24① folgt.", "Schritt 24 1 folgt."), ("Kennwörter¹ gelten.", "Kennwörter^1 gelten.")):
            self.assertEqual(rag.chunk_document(f"## 1 Regel\n{raw}\n")[1][0]["content"], stored)

    def test_word(self) -> None:
        for table in (False, True):
            split = self.word(("Meldung in 24", ""), ("1", "superscript"), (" Stunden, 10", ""), ("6", "superscript"), (" Einträge. Geräte sind ", ""), ("nicht ", "strike"),
                              ("erlaubt, Frist ", ""), ("48 ", "double_strike"), ("24 Tage", ""), (" alt", "style"), (".", ""), table=table)
            self.assertIn("Meldung in 24 Stunden^1, 10^6 Einträge. Geräte sind erlaubt, Frist 24 Tage.", split.chunks[0]["content"])
            self.assertEqual(split.struck, ["nicht", "48", "alt"])

    @staticmethod
    def pdf(*rules: tuple[float, float, float], table: bool = False) -> rag.Split:
        """"Geraete sind nicht erlaubt, …" at 12 pt on y = 700; rules: (x from, x to, height above the baseline)."""
        import io
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen.canvas import Canvas

        buf = io.BytesIO()
        c = Canvas(buf, pagesize=A4)
        for y, parts in ((730, [("1 Regel", 12, 0)]), (700, [("Geraete sind nicht erlaubt, Meldung in 24", 12, 0), ("1", 7, 5), (" Stunden, bis 10", 12, 0), ("6", 7, 5), (" Eintraege.", 12, 0)]),
                         (684, [("Ein Ausweis wird im ganzen Betrieb getragen.", 12, 0)])):
            t = c.beginText(60, y)
            for text, size, rise in parts:
                t.setFont("Helvetica", size)
                t.setRise(rise)
                t.textOut(text)
            c.drawText(t)
        start = 60 + c.stringWidth("Geraete sind ", "Helvetica", 12)
        for a, b, up in rules:
            c.line(start + a, 700 + up, start + b, 700 + up)
        c.save()
        return rag.parse_upload("a.pdf", buf.getvalue())

    def test_pdf(self) -> None:
        text = lambda s: " ".join(c["content"] for c in s.chunks)  # noqa: E731
        plain = self.pdf()
        self.assertIn("Geraete sind nicht erlaubt, Meldung in 24 Stunden^1, bis 10^6 Eintraege.", text(plain))
        self.assertEqual((plain.struck, plain.crossed), ([], []))
        struck = self.pdf((0, 27, 3.5))
        self.assertIn("Geraete sind erlaubt, Meldung in 24 Stunden^1", text(struck))
        self.assertEqual((struck.struck, struck.crossed), (["nicht"], []))
        for up in (-1.5, 11):  # an underline, a border above
            self.assertEqual(self.pdf((0, 27, up)), plain)
        long = self.pdf((-200, 27, 3.5))  # begins far left of the text: named, not left out
        self.assertEqual((text(long), long.struck, long.crossed), (text(plain), [], ["Geraete sind nicht"]))

    def test_the_draft_names_what_was_left_out(self) -> None:
        fresh_db([])
        out = rag.stage_document(token("L2"), doc_name="Haus.docx", text=self.word(("Besucher sind ", ""), ("nicht ", "strike"), ("willkommen.", "")), min_role="L1")
        self.assertEqual(out["diff"]["struckText"], ["nicht"])
        detail = rag.read_db()["audit_logs"][-1]["detail"]
        self.assertIn("ausgelassen: 1 Stelle(n)", detail)
        self.assertNotIn("nicht", detail)


def _grid(data, widths, repeat=1, spans=()):
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle

    t = Table(data, colWidths=widths, repeatRows=repeat)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("VALIGN", (0, 0), (-1, -1), "TOP")] +
                          [("SPAN", a, b) for a, b in spans]))
    return t


try:
    import reportlab  # noqa: F401
    HAVE_REPORTLAB = True
except ImportError:
    HAVE_REPORTLAB = False


@unittest.skipUnless(HAVE_REPORTLAB, "reportlab (engine/requirements-dev.txt) not installed")
class PdfRuledTables(unittest.TestCase):
    """pdfplumber on ruled tables (class b): every row on its own with the right columns (invented content)."""

    @staticmethod
    def rows(pdf: bytes) -> list[dict[str, str]]:
        """Data rows of the parsed Markdown tables as {header: cell}."""
        out, header = [], None
        for ln in rag.parse_document("Test.pdf", pdf).splitlines():
            if ln.startswith("|---"):
                continue
            if not ln.startswith("| "):
                header = None
                continue
            cells = [c.strip() for c in ln.strip("| ").split(" | ")]
            if header is None:
                header = cells
            else:
                out.append(dict(zip(header, cells)))
        return out

    def test_padded_header_cells_and_column_spans(self) -> None:
        """Word draws a header cell as three (padding, text, padding) and one body cell below them."""
        def story(st):
            rows = [["", "Rolle", "", "", "Aufgabe", ""], ["Tierpfleger", "", "", "Füttern", "", ""], ["Kasse", "", "", "Karten verkaufen", "", ""],
                    ["Alle melden Unfälle sofort", "", "", "", "", ""]]
            t = _grid(rows, [8, 90, 8, 8, 160, 8], spans=[((0, n), (2, n)) for n in (1, 2)] + [((3, n), (5, n)) for n in (1, 2)] + [((0, 3), (5, 3))])
            t.setStyle([("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")])
            return [t]
        text = " ".join(c["content"] for c in rag.chunk_document(rag.parse_document("Test.pdf", ruled_pdf(story)))[1])
        self.assertIn("Rolle: Tierpfleger | Aufgabe: Füttern.", text)
        self.assertIn("Rolle: Kasse | Aufgabe: Karten verkaufen.", text)
        self.assertIn("]: Alle melden Unfälle sofort.", text)  # it stands below both labels; nothing from the row above beside it

    def test_text_beside_a_ruled_label_column_is_kept(self) -> None:
        def story(st):
            from reportlab.lib import colors
            from reportlab.platypus import Table, TableStyle
            t = Table([["Zweck", "", "Schutz der Tiere"], ["Dauer", "", "Unbegrenzt gültig"]], colWidths=[60, 40, 200])
            t.setStyle(TableStyle([("GRID", (0, 0), (1, -1), 0.5, colors.black)]))
            return [t]
        raw = rag.parse_document("Test.pdf", ruled_pdf(story))
        self.assertIn("Schutz der Tiere", raw)
        self.assertIn("Unbegrenzt gültig", raw)

    def test_split_words_in_cells(self) -> None:
        def story(st):
            from reportlab.platypus import Paragraph as P
            return [P("Die Fütterung und die Pflege ist die Aufgabe der Leitung.", st["BodyText"]),
                    _grid([["Aufgabe", "Wer"], ["Fütte-\nrung der Rob-\nben", "Tages-\nund Nachtdienst"]], [120, 160])]
        text = " ".join(c["content"] for c in rag.chunk_document(rag.parse_document("Test.pdf", ruled_pdf(story)))[1])
        self.assertIn("Fütterung der Robben: Tages- und Nachtdienst", text)

    def test_wrapped_cells_and_header_with_running_text(self) -> None:
        def story(st):
            from reportlab.platypus import Paragraph as P, Spacer
            cell = st["BodyText"]
            rows = [[P("Futterart", cell), P("Fütterungs&shy;intervall laut Tierarzt", cell), P("Zuständige Pflegekraft", cell)],
                    [P("Frischfisch für Pinguine und Seehunde aus dem Kühlhaus", cell), P("2 Mal täglich", cell), P("Revier Nord mit Vertretung", cell)],
                    [P("Heu", cell), P("alle 3 Tage nach Sichtprüfung des Lagers", cell), P("Revier Süd", cell)],
                    [P("Insekten", cell), P("wöchentlich", cell), P("Terrarienteam", cell)]]
            return [P("§ 1 Fütterung", st["Heading2"]), P("Die folgende Übersicht regelt die Fütterung im Tierpark. Abweichungen "
                    "genehmigt die Zooleitung schriftlich.", cell), Spacer(1, 8), _grid(rows, [170, 150, 140]), Spacer(1, 8),
                    P("Nach jeder Fütterung wird das Futterbuch abgezeichnet.", cell)]
        h = ("Futterart", "Fütterungsintervall laut Tierarzt", "Zuständige Pflegekraft")  # wrapped header cells joined
        self.assertEqual(self.rows(ruled_pdf(story)), [
            dict(zip(h, ("Frischfisch für Pinguine und Seehunde aus dem Kühlhaus", "2 Mal täglich", "Revier Nord mit Vertretung"))),
            dict(zip(h, ("Heu", "alle 3 Tage nach Sichtprüfung des Lagers", "Revier Süd"))),
            dict(zip(h, ("Insekten", "wöchentlich", "Terrarienteam")))])
        text = rag.parse_document("Test.pdf", ruled_pdf(story))
        flat = " ".join(text.split())
        self.assertIn("Abweichungen genehmigt die Zooleitung schriftlich.", flat)  # running text around the table stays
        self.assertIn("Nach jeder Fütterung wird das Futterbuch abgezeichnet.", flat)
        _, chunks = rag.chunk_document(text)  # → self-contained statements in the existing row format
        self.assertIn("Tabelle [§1 Fütterung]: Futterart: Heu | Fütterungsintervall laut Tierarzt: alle 3 Tage nach Sichtprüfung des "
                      "Lagers | Zuständige Pflegekraft: Revier Süd.", " ".join(c["content"] for c in chunks))

    def test_table_across_page_break(self) -> None:
        for repeat in (1, 0):  # header repeated on the next page, or not
            def story(st, repeat=repeat):
                from reportlab.platypus import Paragraph as P, Spacer
                rows = [["Gehege", "Reinigung", "Kontrolle"]] + [[f"Gehege {n}", f"{n} Tage", f"Team {n}"] for n in range(1, 61)]
                return [P("§ 2 Reinigung", st["Heading2"]), P("Einleitender Text zur Reinigung.", st["BodyText"]), Spacer(1, 300),
                        _grid(rows, [150, 150, 150], repeat=repeat)]
            rows = self.rows(ruled_pdf(story))
            self.assertEqual(rows, [{"Gehege": f"Gehege {n}", "Reinigung": f"{n} Tage", "Kontrolle": f"Team {n}"} for n in range(1, 61)], repeat)

    def test_table_over_many_pages_keeps_its_labels(self) -> None:
        for first in (True, False):  # the table starts on the first page, or below a heading
            def story(st, first=first):
                from reportlab.platypus import Paragraph as P
                rows = [["Gehege", "Reinigung", "Kontrolle"]] + [[f"Gehege {n}", f"{n % 7} Tage", f"Team {n % 5}"] for n in range(1, 131)]
                return ([] if first else [P("§ 2 Reinigung", st["Heading2"])]) + [_grid(rows, [150, 150, 150])]
            text = " ".join(c["content"] for c in rag.chunk_document(rag.parse_document("Test.pdf", ruled_pdf(story)))[1])
            self.assertEqual([n for n in range(1, 131) if f"Gehege: Gehege {n} | Reinigung: {n % 7} Tage | Kontrolle: Team {n % 5}." not in text], [], first)

    def test_an_empty_value_makes_no_header(self) -> None:
        def story(st):
            return [_grid([["Version", "2.1"], ["Ersetzt", ""], ["Futterfrist", "24 Stunden"]], [150, 150])]
        text = " ".join(c["content"] for c in rag.chunk_document(rag.parse_document("Form.pdf", ruled_pdf(story)))[1])
        self.assertIn("Futterfrist: 24 Stunden", text)
        self.assertNotIn("Version: Futterfrist", text)

    def test_two_row_header_and_row_span(self) -> None:
        def story(st):
            rows = [["Artikel", "Preis", ""], ["", "netto", "brutto"], ["Brezel", "1 EUR", "1,07 EUR"], ["Semmel", "2 EUR", "2,14 EUR"]]
            return [_grid(rows, [150, 150, 150], repeat=2, spans=[((1, 0), (2, 0)), ((0, 0), (0, 1))])]
        self.assertEqual(self.rows(ruled_pdf(story)), [{"Artikel": "Brezel", "Preis netto": "1 EUR", "Preis brutto": "1,07 EUR"},
                                                       {"Artikel": "Semmel", "Preis netto": "2 EUR", "Preis brutto": "2,14 EUR"}])

    # ── each value has the label that stands above it, or none (cells drawn one by one: x from, x to, text) ──
    @staticmethod
    def drawn(*pages: list[tuple[float, list[tuple[float, float, str]]]], bold: bool = True) -> bytes:
        """Pages of rows (height, cells); "^" in a cell: turned text; a cell may be higher than its row: (x, x, text, height).
        bold: the first row of the first page; a row whose height is negative is bold on every page."""
        import io
        from reportlab.pdfgen.canvas import Canvas

        buf = io.BytesIO()
        c = Canvas(buf, pagesize=(595, 842))
        for n, rows in enumerate(pages):
            y = 760.0
            for i, (height, cells) in enumerate(rows):
                strong, height = height < 0 or bold and n == i == 0, abs(height)
                for x0, x1, text, *more in cells:
                    high = more[0] if more else height
                    c.rect(x0, y - high, x1 - x0, high)
                    c.setFont("Helvetica-Bold" if strong else "Helvetica", 9)
                    if text.startswith("^"):
                        c.saveState()
                        c.translate((x0 + x1) / 2 + 3, y - high + 3)
                        c.rotate(90)
                        c.drawString(0, 0, text[1:])
                        c.restoreState()
                    else:
                        c.drawString(x0 + 3, y - 11, text)
                y -= height
            c.showPage()
        c.save()
        return buf.getvalue()

    def said(self, *pages, **how) -> tuple[str, list[int]]:
        split = rag.parse_upload("Test.pdf", self.drawn(*pages, **how))
        return " ".join(c["content"] for c in split.chunks), getattr(split, "unsure", [])

    def test_turned_heads_with_more_lines_than_the_rows(self) -> None:
        """Each line of a turned head in a cell of its own, with padding beside it; the rows below have three plain columns."""
        head = [(60, 200, "Gefahr"), (200, 206, ""), (206, 218, "^Vertrau-"), (218, 230, "^lichkeit"), (230, 236, ""), (236, 254, "^Echtheit"), (254, 260, ""),
                (260, 266, ""), (266, 278, "^Verfueg-"), (278, 290, "^barkeit"), (290, 296, "")]
        row = lambda a, b, c, d: (18, [(60, 200, a), (200, 233, b), (233, 260, c), (260, 296, d)])  # noqa: E731
        text, unsure = self.said([(60, head), row("Feuer", "", "x", "x"), row("Abhoeren", "x", "", ""), row("Ausfall", "", "", "x"), row("Sabotage", "x", "x", "x")])
        for line in ("Gefahr: Feuer | Echtheit: x | Verfuegbarkeit: x.", "Gefahr: Abhoeren | Vertraulichkeit: x.", "Gefahr: Ausfall | Verfuegbarkeit: x.",
                     "Gefahr: Sabotage | Vertraulichkeit: x | Echtheit: x | Verfuegbarkeit: x."):
            self.assertIn(line, text)
        self.assertEqual(unsure, [])

    def test_a_label_between_two_columns_is_nobodys(self) -> None:
        text, unsure = self.said([(18, [(60, 200, "Vorfall"), (200, 330, "Meldefrist"), (330, 460, "Loeschfrist")]),
                                  *((18, [(60, 200, a), (200, 270, b), (270, 460, c)]) for a, b, c in (("Verlust", "24 Stunden", "3 Jahre"), ("Diebstahl", "sofort", "5 Jahre")))])
        self.assertIn("Vorfall: Verlust | Meldefrist: 24 Stunden | 3 Jahre.", text)
        self.assertIn("]: Vorfall; Meldefrist; Loeschfrist.", text)  # no label gets lost
        self.assertEqual(unsure, [1])

    def test_an_empty_column_keeps_its_label_to_itself(self) -> None:
        text, unsure = self.said([(18, [(60, 160, "Raum"), (160, 260, "Ausnahme"), (260, 360, "Frist")]),
                                  *((18, [(60, 160, a), (160, 260, ""), (260, 360, b)]) for a, b in (("Lager", "2 Tage"), ("Buero", "4 Tage")))])
        self.assertIn("Raum: Lager | Frist: 2 Tage.", text)
        self.assertIn("Raum: Buero | Frist: 4 Tage.", text)
        self.assertIn("]: Raum; Ausnahme; Frist.", text)
        self.assertEqual(unsure, [])

    def test_values_that_never_stand_side_by_side_are_two_columns(self) -> None:
        head = [(60, 160, "Schaden"), (160, 240, ""), (240, 320, "hoch"), (320, 400, "")]
        text, _ = self.said([(18, head), (18, [(60, 160, "Brand"), (160, 240, ""), (240, 320, "x"), (320, 400, "")]),
                             (18, [(60, 160, "Kratzer"), (160, 240, "x"), (240, 320, ""), (320, 400, "")]), (18, [(60, 160, "Wasser"), (160, 240, ""), (240, 320, ""), (320, 400, "x")])])
        self.assertIn("Schaden: Brand | hoch: x.", text)
        self.assertIn("Schaden: Kratzer | x.", text)
        self.assertIn("Schaden: Wasser | x.", text)

    def test_merged_cells_in_head_and_rows(self) -> None:
        text, unsure = self.said([(18, [(60, 160, "Bereich"), (160, 360, "Frist")]), (18, [(60, 160, "Hof"), (160, 260, "2 Tage"), (260, 360, "4 Tage")]),
                                  (18, [(60, 160, "Tor", 36), (160, 360, "sofort")]), (18, [(160, 260, "1 Tag"), (260, 360, "3 Tage")])])
        for line in ("Bereich: Hof | Frist: 2 Tage | Frist: 4 Tage.", "Bereich: Tor | Frist: sofort.", "Bereich: Tor | Frist: 1 Tag | Frist: 3 Tage."):
            self.assertIn(line, text)
        self.assertEqual(unsure, [])
        text, _ = self.said([(18, [(60, 160, "Bereich"), (160, 260, "Meldung"), (260, 360, "Loeschung")]), (18, [(60, 160, "Hof"), (160, 260, "2 Tage"), (260, 360, "4 Tage")]),
                             (18, [(60, 160, "Tor"), (160, 360, "sofort")])])
        self.assertIn("Bereich: Hof | Meldung: 2 Tage | Loeschung: 4 Tage.", text)
        self.assertIn("Bereich: Tor | sofort.", text)  # it counts for both, so neither label alone is right

    def test_rest_of_a_table_on_the_next_page(self) -> None:
        full = [(60, 160, "Raum"), (160, 260, "Reinigung"), (260, 360, "Kontrolle")]
        slim = [(60, 160, "Raum"), (160, 166, ""), (166, 254, "Reinigung"), (254, 260, ""), (260, 360, "Kontrolle")]
        row = lambda a, b, c: (18, [(60, 160, a), (160, 260, b), (260, 360, c)])  # noqa: E731
        first = [row("Lager", "2 Tage", "Team A"), row("Buero", "3 Tage", "Team B")]
        for head in (full, slim):
            for again in ([], [(-18, head)]):
                text, unsure = self.said([(18, head), *first], [*again, row("Kueche", "1 Tag", "Team C"), row("Flur", "9 Tage", "Team D")])
                for line in ("Raum: Buero | Reinigung: 3 Tage | Kontrolle: Team B.", "Raum: Kueche | Reinigung: 1 Tag | Kontrolle: Team C.", "Raum: Flur | Reinigung: 9 Tage | Kontrolle: Team D."):
                    self.assertIn(line, text, (len(head), len(again)))
                self.assertEqual((text.count("Reinigung: Reinigung"), unsure), (0, []))
        # a footer below the table is no text after it
        note = lambda n: (18, [(60, 60, f"Hausordnung Seite {n}")])  # noqa: E731
        gap = lambda rows: (760 - 40 - sum(h for h, _ in rows), [])  # noqa: E731
        two = [row("Kueche", "1 Tag", "Team C"), row("Flur", "9 Tage", "Team D")]
        text, _ = self.said([(18, full), *first, gap([(18, 0), *first]), note(1)], [*two, gap(two), note(2)])
        self.assertIn("Raum: Kueche | Reinigung: 1 Tag | Kontrolle: Team C.", text)
        text, _ = self.said([(18, full), *first, (30, []), note(1)], [*two, gap(two), note(2)])  # text right below it: the next table is a new one
        self.assertNotIn("Raum: Kueche", text)
        # a new table with a head of its own in the same columns
        text, _ = self.said([(18, full), *first], [(-18, [(60, 160, "Geraet"), (160, 260, "Frist"), (260, 360, "Leitung")]), row("Laptop", "5 Jahre", "Team E"), row("Telefon", "2 Jahre", "Team F")])
        self.assertIn("Geraet: Laptop | Frist: 5 Jahre | Leitung: Team E.", text)
        # other columns, no head: nobody knows
        text, unsure = self.said([(18, full), *first], [(18, [(60, 120, "Kueche"), (120, 200, "1 Tag"), (200, 360, "Team C")]), (18, [(60, 120, "Flur"), (120, 200, "9 Tage"), (200, 360, "Team D")])])
        self.assertIn("Flur | 9 Tage | Team D.", text)
        self.assertEqual(unsure, [2])

    def test_a_form_or_a_numbered_list_has_no_head(self) -> None:
        text, unsure = self.said([(18, [(60, 160, "Fassung"), (160, 360, "3.1")]), (18, [(60, 160, "Frist"), (160, 360, "24 Stunden")])], bold=False)
        self.assertIn("Frist: 24 Stunden", text)
        text, unsure = self.said([(18, [(60, 90, f"{n}."), (90, 200, a), (200, 360, b)]) for n, a, b in ((1, "Entwurf", "Die Leitung schreibt."), (2, "Pruefung", "Der Rat liest."), (3, "Start", "Es gilt."))])
        self.assertIn("2. | Pruefung | Der Rat liest.", text)
        self.assertIn("1. | Entwurf | Die Leitung schreibt.", text)
        self.assertEqual(unsure, [])

    def test_ticks_and_crosses_of_symbol_fonts(self) -> None:
        """Word writes them as U+F0xx in Wingdings: ticked, not ticked and unknown stay apart."""
        import io
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject
        from reportlab.pdfgen.canvas import Canvas

        buf = io.BytesIO()
        c = Canvas(buf, pagesize=(595, 842))
        c.grid([60, 200, 300], [640, 660, 680, 700, 720])
        for y, name, mark in ((705, "Raum", None), (685, "Lager", 0xFC), (665, "Hof", 0xA8), (645, "Tor", 0x21)):
            c.setFont("Helvetica-Bold" if mark is None else "Helvetica", 9)
            c.drawString(64, y, name)
            if mark is None:
                c.drawString(204, y, "Zutritt")
            else:
                c._code.append(f"BT /F9 9 Tf 1 0 0 1 204 {y} Tm <{mark:02x}> Tj ET")
        c.save()
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(buf.getvalue())))
        cmap = DecodedStreamObject()
        cmap.set_data(b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <00> <FF> endcodespacerange "
                      b"1 beginbfrange <20> <FF> <F020> endbfrange endcmap end end")
        fonts = writer.pages[0]["/Resources"]["/Font"]
        font = fonts["/F1"].clone(writer, force_duplicate=True)
        name = NameObject("/ABCDEF+Wingdings-Regular")
        look = DictionaryObject({NameObject("/Type"): NameObject("/FontDescriptor"), NameObject("/FontName"): name, NameObject("/Flags"): NumberObject(4)})
        font.update({NameObject("/BaseFont"): name, NameObject("/FontDescriptor"): writer._add_object(look), NameObject("/ToUnicode"): writer._add_object(cmap)})
        fonts[NameObject("/F9")] = writer._add_object(font)
        out = io.BytesIO()
        writer.write(out)
        split = rag.parse_upload("Test.pdf", out.getvalue())
        text = " ".join(c["content"] for c in split.chunks)
        for line in ("Raum: Lager | Zutritt: ✓.", "Raum: Hof | Zutritt: ☐.", "Raum: Tor | Zutritt: \ufffd."):
            self.assertIn(line, text)
        self.assertEqual(split.unread, [1])

    def test_a_related_symbol_font_is_not_guessed(self) -> None:
        """Wingdings 3 holds arrows where Wingdings holds boxes."""
        from types import SimpleNamespace
        from engine.ingest.parse import _read_symbols

        chars = [{"text": "\uf072", "fontname": f} for f in ("ABCDEF+Wingdings3", "ABCDEF+Wingdings-Regular")]
        _read_symbols(SimpleNamespace(chars=chars))
        self.assertEqual([c["text"] for c in chars], ["\uf072", "☐"])

    def test_the_draft_names_the_page(self) -> None:
        fresh_db([])
        pdf = self.drawn([(18, [(60, 200, "Vorfall"), (200, 330, "Meldefrist"), (330, 460, "Loeschfrist")]), (18, [(60, 200, "Verlust"), (200, 270, "24 Stunden"), (270, 460, "3 Jahre")])])
        out = rag.stage_document(token("L2"), doc_name="Haus.pdf", text=rag.parse_upload("Haus.pdf", pdf), min_role="L1")
        self.assertEqual(out["diff"]["unsureTablePages"], [1])
        self.assertIn("Tabelle nicht eindeutig: Seite 1", rag.read_db()["audit_logs"][-1]["detail"])


class TextExports(unittest.TestCase):
    """Plain-text/Markdown export classes: HTML remnants, pipe tables with blank lines and wrapped rows, ASCII tables
    without outer pipes (invented content)."""

    @staticmethod
    def statements(name: str, text: str) -> str:
        _, chunks = rag.chunk_document(rag.parse_document(name, text.encode("utf-8-sig")))
        return " ".join(c["content"] for c in chunks)

    def test_html_remnants_and_crlf(self) -> None:
        raw = rag.parse_document("faq.txt", "Frage: Kaffee &amp; Tee?<br>Antwort:&nbsp;Nur in der K&uuml;che &gt; 2. Stock.\r\n".encode("utf-8-sig"))
        self.assertEqual(raw.strip(), "Frage: Kaffee & Tee?\nAntwort: Nur in der Küche > 2. Stock.")

    def test_pipe_table_with_blank_lines_and_wrapped_cells(self) -> None:
        text = ("## 1 Geräte\n\n| Gerät      | Zweck                   | Wartung |\n|------------|-------------------------|---------|\n\n"
                "| Ofen 1     | Brot, Brötchen,         | 6 Monate |\n|            | Gebäck                  |          |\n\n"
                "| Kühlraum   | Lagerung                | 12 Monate |\n")
        st = self.statements("geraete.md", text)
        self.assertIn("Gerät: Ofen 1 | Zweck: Brot, Brötchen, Gebäck | Wartung: 6 Monate", st)
        self.assertIn("Gerät: Kühlraum | Zweck: Lagerung | Wartung: 12 Monate", st)

    def test_continuation_row_without_blank_lines(self) -> None:
        text = "| Raum | Schlüssel |\n|---|---|\n| Archiv | Hausmeister |\n|  | und Empfang |\n| Labor | Laborleitung |\n"
        st = self.statements("raeume.md", text)
        self.assertIn("Raum: Archiv | Schlüssel: Hausmeister und Empfang", st)
        self.assertIn("Raum: Labor | Schlüssel: Laborleitung", st)

    def test_ascii_table_without_outer_pipes(self) -> None:
        text = ("Aufbewahrung der Unterlagen\n\nUnterlage            | Frist\n---------------------+--------------\n"
                "Stundenzettel        | 2 Jahre\nUrlaubsantrag        | 1 Jahr nach Ende\n\nWeiterer Text.\n")
        st = self.statements("fristen.txt", text)
        self.assertIn("Unterlage: Stundenzettel | Frist: 2 Jahre", st)
        self.assertIn("Unterlage: Urlaubsantrag | Frist: 1 Jahr nach Ende", st)


@unittest.skipUnless(HAVE_REPORTLAB, "reportlab (engine/requirements-dev.txt) not installed")
class PdfTwoColumns(unittest.TestCase):
    def test_columns_are_read_one_after_the_other(self) -> None:
        import io
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import BaseDocTemplate, Frame, FrameBreak, PageTemplate, Paragraph
        st = getSampleStyleSheet()["BodyText"]
        left = ("Gäste melden sich am Empfang im Erdgeschoss an und erhalten dort einen Gästeausweis mit Foto. " * 4).strip()
        right = ("Das Rauchen ist nur auf der Dachterrasse erlaubt, niemals in den Werkstätten oder Lagern. " * 4).strip()
        buf = io.BytesIO()
        doc = BaseDocTemplate(buf, pagesize=A4)
        w, h = A4
        doc.addPageTemplates([PageTemplate(frames=[Frame(60, 100, w / 2 - 75, h - 200), Frame(w / 2 + 15, 100, w / 2 - 75, h - 200)])])
        doc.build([Paragraph(left, st), FrameBreak(), Paragraph(right, st)])
        flat = " ".join(rag.parse_document("Merkblatt.pdf", buf.getvalue()).split())
        self.assertIn(left, flat)  # the left column as one text, not interleaved with the right one
        self.assertIn(right, flat)


class DocumentNames(unittest.TestCase):
    def test_same_rule_as_node(self) -> None:
        # kept characters: letters, digits, space . _ - & , ( )
        self.assertEqual(rag.safe_doc_name("Richtlinie für IAM, Endgeräte & Wechselmedien (v2).pdf"), "Richtlinie für IAM, Endgeräte & Wechselmedien (v2).pdf")
        self.assertEqual(rag.safe_doc_name("a/b\\c<d>|e?.md"), "c_d__e_.md")

    def test_same_topic_of_another_house_is_another_series(self) -> None:
        """A name where each side has a word of its own is another document: it must never replace the sections of the first."""
        self.assertFalse(rag.same_series("Tierpark_IT-Hausordnung.pdf", "Freibad_IT-Hausordnung.pdf"))
        self.assertFalse(rag.same_series("Zoo Hausordnung Nord.docx", "Zoo Hausordnung Süd.docx"))
        self.assertTrue(rag.same_series("Zoo_Hausordnung_v1.pdf", "Zoo Hausordnung v2 final.docx"))
        self.assertTrue(rag.same_series("Zoo Hausordnung.pdf", "Zoo Hausordnung überarbeitet.pdf"))

    def test_legacy_underscore_name_is_the_same_series(self) -> None:
        self.assertTrue(rag.same_series("Business Impact Analyse _BIA_ _ Kritikalitätskatalog 2026.pdf", "Business Impact Analyse (BIA) & Kritikalitätskatalog 2026.pdf"))
        self.assertTrue(rag.same_series("Richtlinie für IAM_ Endgeräte _ Wechselmedien.pdf", "Richtlinie für IAM, Endgeräte & Wechselmedien.pdf"))

    def test_reimport_replaces_legacy_document_without_duplicate(self) -> None:
        fresh_db([])
        rag.VECTORS.__init__()
        legacy, new = "Backup _Daten_ _ Archiv.md", "Backup (Daten) & Archiv.md"
        rag.stage_document(token("L2"), doc_name=legacy, text="## §1 Zweck\nBackups werden täglich erstellt.\n", min_role="L2")
        rag.approve_diff(token("L3"), rag.read_db()["staged_diffs"][0]["id"])
        out = rag.stage_document(token("L2"), doc_name=new, text="## §1 Zweck\nBackups werden stündlich erstellt.\n", min_role="L2")
        self.assertEqual(decide(out["diff"]["id"], legacy)["replacesDoc"], legacy)
        rag.approve_diff(token("L3"), out["diff"]["id"])
        self.assertEqual({c["docName"] for c in rag.read_db()["live_chunks"]}, {new})


class LongSentences(unittest.TestCase):
    def test_text_before_a_very_long_sentence_stays_before_it(self) -> None:
        text = "Erster Satz über Hunde. " + "Zweiter Satz " + "über sehr viele Tiere " * 40 + "endet hier. Dritter Satz."
        joined = " ".join(c["content"] for c in rag.chunk_document("§ 1 Regeln\n" + text)[1])
        self.assertEqual(joined, text)


class PageFurniture(unittest.TestCase):
    """Running lines, tables of contents, line-end hyphens, headings of real office PDFs (invented content; a form feed separates pages)."""

    @staticmethod
    def pages(*bodies: str) -> str:
        return "\n\n\f\n".join(f"Tierpark Seeblick\nParkordnung, Version 2.1 vom 03.05.2026\n\n{b}\n\n{n} von 9" for n, b in enumerate(bodies, start=1))

    def flat(self, text: str) -> str:
        return " ".join(f"{c['section']} {c['content']}" for c in rag.chunk_document(text)[1])

    def test_running_lines_stay_once(self) -> None:
        text = self.pages("§ 1 Zutritt\nHunde sind an der Leine zu führen, auch wenn die", "Wege leer sind.", "§ 2 Fütterung\nBesucher füttern keine Tiere.")
        flat = self.flat(text)
        self.assertEqual((flat.count("Tierpark Seeblick"), flat.count("Version 2.1"), flat.count("von 9")), (1, 1, 0))
        self.assertIn("auch wenn die", flat)
        self.assertEqual(rag.removed_lines(text), 7)  # two header lines on pages 2 and 3, three page numbers

    def test_page_counter_line_stays_once_without_its_counter(self) -> None:
        text = "Hunde an die Leine.\n\nParkordnung, Version 4 Seite 1 von 2\n\n\f\nKein Feuer.\n\nParkordnung, Version 4 Seite 2 von 2"
        flat = self.flat(text)
        self.assertEqual((flat.count("Version 4"), flat.count("Seite"), rag.removed_lines(text)), (1, 0, 1))

    def test_line_beside_the_counter_stays_when_its_number_changes(self) -> None:
        text = "Hunde an die Leine.\nHöchstens 3 Gäste Seite 1 von 2\n\n\f\nKein Feuer.\nHöchstens 8 Gäste Seite 2 von 2"
        self.assertIn("Höchstens 8 Gäste", self.flat(text))

    def test_section_headings_at_page_tops_stay(self) -> None:
        text = "\n\n\f\n".join(f"Anlage {n}\nRegel Nummer {w} gilt für alle Besucher." for n, w in enumerate(("eins", "zwei", "drei"), start=1))
        self.assertIn("Anlage 3", self.flat(text))

    def test_only_a_page_counter_may_differ_in_a_running_line(self) -> None:
        def flat(*edge: str) -> str:
            return self.flat("\n\n\f\n".join(f"Gehege {w}\nDas Gehege {w} führt eine eigene Liste.\n{e}" for w, e in zip(("Nord", "Süd", "Ost", "West"), edge)))

        rules = ["Futterliste aufbewahren: 10 Jahre", "Futterliste aufbewahren: 6 Jahre", "Futterliste aufbewahren: 2 Jahre", "Futterliste aufbewahren: 3 Jahre"]
        self.assertEqual([r for r in rules if r not in flat(*rules)], [])
        rising = [f"Futterliste aufbewahren: {n} Jahre" for n in (5, 6, 7, 8)]
        self.assertEqual([r for r in rising if r not in flat(*rising)], [])
        values = ["10 %", "25 %", "40 %", "5 %"]
        self.assertEqual([v for v in values if v not in flat(*values)], [])
        self.assertEqual(flat(*(f"Parkordnung 2026 | {n}" for n in range(7, 11))).count("Parkordnung 2026"), 1)

    def test_header_inside_a_page_or_a_short_document_stays(self) -> None:
        self.assertEqual(rag.removed_lines("Parkordnung\nErste Regel.\n\n\f\nParkordnung\nZweite Regel."), 0)

    def test_table_of_contents(self) -> None:
        body = "\n1. Zweck\nDie Ordnung schützt die Tiere.\n2. Öffnungszeiten im Winter\nDer Park schließt um 16 Uhr.\n3. Haftung\nEltern haften für ihre Kinder.\n"
        toc = "Inhalt\n1. Zweck ........ 2\n2. Öffnungszeiten im Winter ........ 3\n3. Haftung ........ 5\n"
        self.assertEqual([c["section"] for c in rag.chunk_document(toc + body)[1]], ["§1 Zweck", "§2 Öffnungszeiten im Winter", "§3 Haftung"])
        self.assertEqual(rag.removed_lines(toc + body), 4)
        prices = "Eintritt Erwachsene 12\nEintritt Kinder 14\nEintritt Gruppen 20\n"  # no such titles later: content, not contents
        self.assertEqual(rag.removed_lines(prices + body), 0)

    def test_a_list_of_values_is_no_table_of_contents(self) -> None:
        values = "§ 1 Grenzwerte\nBesucherzahl 12\nRuhezeit 15\nFuttermenge 90\n"
        self.assertIn("Besucherzahl 12", self.flat(values + "§ 2 Erläuterung\nDie Besucherzahl gilt je Gehege.\nDie Ruhezeit gilt nachts.\nDie Futtermenge gilt je Tier.\n"))
        # sections named after the values: the numbers are no pages of this two-page document
        named = values + "\n\f\n" + "".join(f"{t}\nDas regelt die Leitung.\n" for t in ("Besucherzahl", "Ruhezeit", "Futtermenge"))
        self.assertIn("Futtermenge 90", self.flat(named))
        pages = ["Inhalt\n1. Zweck 3\n2. Pflege 4\n3. Haftung 5"] + [f"{t}\nDas regelt {w} im Park." for t, w in (("1. Zweck", "die Leitung"), ("2. Pflege", "das Team"), ("3. Haftung", "der Anhang"))]
        self.assertEqual([c["section"] for c in rag.chunk_document("\n\n\f\n".join(pages))[1]], ["§1 Zweck", "§2 Pflege", "§3 Haftung"])

    def test_an_overview_of_values_without_pages_stays(self) -> None:
        rest = "".join(f"## {t}\nDas regelt die Leitung.\n\n" for t in ("Mindestalter", "Gruppengröße", "Öffnung in Tagen"))
        for rows in ("Mindestalter 12\nGruppengröße 24\nÖffnung in Tagen 90\n", "| Wert | Zahl |\n|---|---|\n| Mindestalter | 12 |\n| Gruppengröße | 24 |\n| Öffnung in Tagen | 90 |\n"):
            text = f"## Übersicht\n{rows}\n{rest}"
            self.assertEqual([n for n in ("12", "24", "90") if n not in self.flat(text)], [])

    def test_a_short_value_at_every_page_edge_stays(self) -> None:
        bodies = [f"Gehege {w}\nNach einem Ausfall läuft die Pumpe {w} wieder nach höchstens\n24 h" for w in ("Nord", "Süd", "Ost")]
        self.assertEqual(self.flat("\n\n\f\n".join(bodies)).count("24 h"), 3)
        self.assertEqual(rag.removed_lines("\n\n\f\n".join(f"Gehege {w}\n- {n} -" for n, w in enumerate(("Nord", "Süd", "Ost"), start=1))), 3)

    def test_a_wrapped_date_or_number_is_no_list_item(self) -> None:
        for text in ("Die Übergangszeit endet am\n31. Dezember 2026.", "Die Prüfung folgt im\n3. Quartal.", "Gefüttert wird höchstens 3\nx pro Tag."):
            self.assertIn(" ".join(text.split()), self.flat(text))
        self.assertIn("Apfel. Birne. Kürbis.", self.flat("Erlaubt sind\n1. Apfel\n2. Birne\n3. Kürbis\n"))
        self.assertIn("Apfel. Birne.", self.flat("Erlaubt sind\nx Apfel\nx Birne\n"))

    def test_a_short_rule_before_the_first_heading_stays(self) -> None:
        self.assertIn("Hunde nur an der Leine", self.flat("Hunde nur an der Leine.\n\n§ 1 Zweck\nDie Ordnung schützt die Tiere.\n"))

    def test_split_words(self) -> None:
        de = "Die Fütte-\nrung ist die Aufgabe der Pflege und der Leitung. Futter- und\nWasserstellen sowie Heu-\nund Strohlager sind sauber."
        self.assertIn("Die Fütterung ist die Aufgabe", self.flat(de))
        self.assertIn("Heu- und Strohlager", self.flat(de))
        en = "The keeper of the park is the owner of the long-\nterm plan and of the feed-\ning list. The feeding of seals is free."
        self.assertIn("long-term plan and of the feeding list", self.flat(en))
        self.assertIn("Besucher-WLAN", self.flat("Das Besucher-\nWLAN ist offen."))

    def test_split_word_over_a_page_break(self) -> None:
        flat = self.flat(self.pages("Die Robben erhalten täglich eine Fütte-", "rung mit Fisch.", "Die Leitung ist zu informieren."))
        self.assertIn("eine Fütterung mit Fisch", flat)

    def test_wrapped_list_items_end_as_sentences(self) -> None:
        flat = self.flat("Verboten sind\n• das Klettern über\nZäune und Mauern\n• offenes Feuer\n")
        self.assertIn("das Klettern über Zäune und Mauern. offenes Feuer.", flat)

    def test_numbered_list_date_and_citation_are_no_headings(self) -> None:
        text = ("1 Zweck\nDie Ordnung gilt überall.\n2.1 Verbote\nEs gilt\n1. Das Betreten der Gehege ist nur dem\nPersonal erlaubt.\n"
                "04. April 2026\n3 Haftungsregeln der Tabelle (siehe Seite 4,\n3 Haftung\nEltern haften.\n")
        self.assertEqual([c["section"] for c in rag.chunk_document(text)[1]], ["§1 Zweck", "§2.1 Verbote", "§3 Haftung"])
        text = "§ 1\nZutritt\nDer Zutritt richtet sich nach\n§ 6 Abs. 1 des Parkgesetzes in jeder Fassung\nund der Ordnung.\n§ 2\nHaftung\nEltern haften.\n"
        self.assertEqual([c["section"] for c in rag.chunk_document(text)[1]], ["§1 Zutritt", "§2 Haftung"])

    def test_removed_lines_are_reported(self) -> None:
        fresh_db([])
        text = self.pages("§ 1 Zutritt\nHunde sind an der Leine zu führen.", "§ 2 Lärm\nMusik ist verboten.", "§ 3 Fütterung\nBesucher füttern keine Tiere.")
        out = rag.stage_document(token("L2"), doc_name="Parkordnung.md", text=text, min_role="L1")
        self.assertEqual((out["diff"]["removedLines"], out["stats"]["removedLines"]), (7, 7))


class WordStructure(unittest.TestCase):
    def test_nested_table_list_and_generated_contents(self) -> None:
        import io
        from docx import Document
        from docx.oxml import OxmlElement
        doc = Document()
        doc.add_heading("Futterplan", 1)
        item = doc.add_paragraph("Heu nur trocken lagern")  # numbered by hand, without a list style
        ppr = item._p.get_or_add_pPr()
        num = OxmlElement("w:numPr")
        num.append(OxmlElement("w:numId"))
        ppr.append(num)
        doc.add_paragraph("Fisch bleibt gekühlt", style="List Bullet")
        table = doc.add_table(rows=2, cols=2)
        for cell, text in zip((c for r in table.rows for c in r.cells), ("Tier", "Futter", "Robbe", "siehe")):
            cell.text = text
        table.rows[0].cells[0].paragraphs[0].runs[0].bold = True
        inner = table.rows[1].cells[1].add_table(rows=1, cols=2)
        inner.rows[0].cells[0].text, inner.rows[0].cells[1].text = "Hering", "4 kg"
        buf = io.BytesIO()
        doc.save(buf)
        text = " ".join(c["content"] for c in rag.chunk_document(rag.parse_document("Plan.docx", buf.getvalue()))[1])
        self.assertIn("Heu nur trocken lagern. Fisch bleibt gekühlt.", text)
        self.assertRegex(text, r"Tier: Robbe \| Futter: siehe Hering 4 kg")

    @staticmethod
    def chunks_of(doc) -> list[dict[str, str]]:
        import io
        buf = io.BytesIO()
        doc.save(buf)
        return rag.chunk_document(rag.parse_document("Plan.docx", buf.getvalue()))[1]

    def test_text_in_content_controls_and_tracked_changes(self) -> None:
        from docx import Document
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        doc = Document()
        doc.add_heading("Zutritt", 1)
        p = doc.add_paragraph("Der Zutritt ist ")
        p._p.append(parse_xml(f'<w:del {nsdecls("w")} w:id="1" w:author="x"><w:r><w:delText>immer </w:delText></w:r></w:del>'))
        p._p.append(parse_xml(f'<w:ins {nsdecls("w")} w:id="2" w:author="x"><w:r><w:t xml:space="preserve">nicht </w:t></w:r></w:ins>'))
        p.add_run("erlaubt, Ausnahmen gelten ")
        p._p.append(parse_xml(f'<w:sdt {nsdecls("w")}><w:sdtContent><w:r><w:t>30 Tage</w:t></w:r></w:sdtContent></w:sdt>'))
        contents = ('<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/></w:docPartObj></w:sdtPr>'
                    '<w:sdtContent><w:p><w:r><w:t>Verzeichnis</w:t></w:r></w:p></w:sdtContent></w:sdt>')
        doc.element.body.insert(2, parse_xml(f'<w:sdt {nsdecls("w")}><w:sdtContent>{contents}<w:p><w:r><w:t>Hunde bleiben an der Leine.</w:t></w:r></w:p></w:sdtContent></w:sdt>'))
        self.assertEqual([c["content"] for c in self.chunks_of(doc)], ["Der Zutritt ist nicht erlaubt, Ausnahmen gelten 30 Tage Hunde bleiben an der Leine."])

    def test_automatic_heading_numbers(self) -> None:
        from docx import Document
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        doc = Document()
        root = doc.part.numbering_part.element
        levels = "".join(f'<w:lvl w:ilvl="{n}"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="{t}"/></w:lvl>'
                         for n, t in enumerate(("%1.", "%1.%2")))
        for num in ("90", "91"):
            root.insert(0, parse_xml(f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{num}">{levels}</w:abstractNum>'))
            root.append(parse_xml(f'<w:num {nsdecls("w")} w:numId="{num}"><w:abstractNumId w:val="{num}"/></w:num>'))

        def head(text: str, level: int, num: str | None = "90") -> None:
            p = doc.add_heading(text, level + 1)
            if num:
                npr = p._p.get_or_add_pPr().get_or_add_numPr()
                npr.get_or_add_ilvl().val, npr.get_or_add_numId().val = level, int(num)
            doc.add_paragraph(f"Regel zu {text} gilt immer.")

        head("Zweck", 0)
        head("Tiere", 0)
        head("Robben", 1)
        head("Becken", 1)
        head("Notausgang", 2, None)
        head("Fische", 1, "91")  # another list, starts again at 1.1
        head("Haftung", 0)
        head("Alt", 0)
        doc.paragraphs[-2].runs[0].font.strike = True  # still counted, as in Word
        head("Ende", 0)
        self.assertEqual([c["section"] for c in self.chunks_of(doc)],
                         ["§1 Zweck", "§2 Tiere", "§2.1 Robben", "§2.2 Becken", "§2.2 Notausgang", "§2 Fische", "§3 Haftung", "§5 Ende"])

    def test_a_heading_without_text_is_kept_by_its_level(self) -> None:
        from docx import Document
        doc = Document()
        for text, level in (("Zugriff", 1), ("Kennwort", 2), ("USB-Sticks sind verboten", 2), ("Ausweis", 1)):
            doc.add_heading(text, level)
            if text in ("Kennwort", "Ausweis"):
                doc.add_paragraph(f"Regel zu {text} gilt immer.")
        self.assertEqual([c["section"] for c in self.chunks_of(doc)], ["§2 Kennwort", "§3 USB-Sticks sind verboten", "§4 Ausweis"])

    def test_table_columns_and_header(self) -> None:
        from docx import Document
        doc = Document()

        def table(rows: list[list[str]]):
            t = doc.add_table(rows=len(rows), cols=len(rows[0]))
            for row, texts in zip(t.rows, rows):
                for cell, text in zip(row.cells, texts):
                    cell.text = text
            doc.add_paragraph("Ende der Tabelle.")
            return t

        table([["Dokument", "Parkordnung"], ["Version", "2.1"]])
        table([["Fassung", "7"], ["Ersetzt", ""], ["Futterfrist", "24 Stunden"]])
        t = table([["", "Empfänger", ""], ["Ereignis", "Polizei", "Presse"], ["Brand", "sofort", ""], ["Flucht", "", "später"]])
        t.rows[0].cells[1].merge(t.rows[0].cells[2])
        long = "Einweisung in die Brandmeldeanlage und in alle Fluchtwege des Parks"
        table([["Pflege", long, "jährlich"], ["Kasse", "Kassenschulung", "einmalig"]])
        text = " ".join(c["content"] for c in self.chunks_of(doc))
        self.assertIn("Dokument: Parkordnung.", text)
        self.assertIn("Version: 2.1.", text)
        self.assertIn("Futterfrist: 24 Stunden.", text)
        self.assertIn("Ereignis: Brand | Empfänger Polizei: sofort.", text)
        self.assertIn("Ereignis: Flucht | Empfänger Presse: später.", text)
        self.assertIn("Kasse | Kassenschulung | einmalig.", text)


class InboxFailures(unittest.TestCase):
    def test_interrupted_file_is_tried_three_times_until_the_restart(self) -> None:
        from unittest import mock
        from engine import inbox
        stop = rag.ApiError(503, "READING_INTERRUPTED", "abgebrochen")
        fresh_db([])
        path = inbox.INBOX_DIR / "Unterbrochen.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Regel\n\nBesucher melden sich am Empfang an.\n", encoding="utf-8")
        self.addCleanup(path.unlink)
        self.addCleanup(inbox.INTERRUPTED.clear)
        with mock.patch.object(inbox, "parse_upload", side_effect=stop) as parse:
            results = [inbox._ingest_file(path, "Test") for _ in range(5)]
        self.assertEqual(([r[0] for r in results], parse.call_count), (["failed"] * 5, 3))
        db = rag.read_db()
        self.assertNotIn(path.name, db["meta"].get("failedFiles", {}))
        self.assertEqual([e["target"] for e in db["audit_logs"] if e["action"] == "INBOX_FAILED"], [path.name])
        inbox.INTERRUPTED.clear()  # what a restart does
        self.assertEqual(inbox._ingest_file(path, "Test")[0], "staged")

    def test_broken_file_is_parsed_once_and_audited_once(self) -> None:  # audit 14: was parsed again on every cycle, never reported
        from unittest import mock
        import engine.inbox as inbox
        fresh_db([])
        inbox.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        bad = inbox.INBOX_DIR / "kaputt.pdf"
        bad.write_bytes(b"%PDF-1.4 kein PDF")
        try:
            with mock.patch.object(inbox, "parse_upload", wraps=inbox.parse_upload) as parse:
                first = rag.sync_watched_inbox(None, system=True)["report"]["failed"]
                second = rag.sync_watched_inbox(None, system=True)["report"]["failed"]
                self.assertEqual(parse.call_count, 1)
                self.assertEqual(first, second)  # still listed as failed, with the same reason
                self.assertEqual(first[0]["file"], "kaputt.pdf")
                self.assertEqual([e["target"] for e in rag.read_db()["audit_logs"] if e["action"] == "INBOX_FAILED"], ["kaputt.pdf"])
                bad.write_bytes(b"%PDF-1.4 immer noch kein PDF")  # a changed file is tried again
                rag.sync_watched_inbox(None, system=True)
                self.assertEqual(parse.call_count, 2)
        finally:
            bad.unlink()

    def test_passing_conflict_is_retried_and_not_audited(self) -> None:  # 409 STALE_BASE says "submit again": not the file's fault
        from unittest import mock
        import engine.inbox as inbox
        fresh_db([])
        inbox.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        doc = inbox.INBOX_DIR / "Regel.md"
        doc.write_text("## §1 Frist\nBackups werden täglich erstellt.\n", encoding="utf-8")
        try:
            with mock.patch.object(inbox, "stage_document", side_effect=rag.ApiError(409, "STALE_BASE", "Bitte erneut einreichen.")) as stage:
                rag.sync_watched_inbox(None, system=True)
                rag.sync_watched_inbox(None, system=True)
            self.assertEqual(stage.call_count, 2)
            self.assertFalse([e for e in rag.read_db()["audit_logs"] if e["action"] == "INBOX_FAILED"])
        finally:
            doc.unlink()

    def test_oversized_file_is_audited_once(self) -> None:
        from unittest import mock
        import engine.inbox as inbox
        fresh_db([])
        inbox.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        big = inbox.INBOX_DIR / "gross.md"
        big.write_text("x" * 50, encoding="utf-8")
        try:
            with mock.patch.object(inbox, "MAX_UPLOAD_BYTES", 10):
                first = rag.sync_watched_inbox(None, system=True)["report"]["failed"]
                second = rag.sync_watched_inbox(None, system=True)["report"]["failed"]
            self.assertEqual((first, [e["file"] for e in second]), (second, ["gross.md"]))
            self.assertEqual([e["target"] for e in rag.read_db()["audit_logs"] if e["action"] == "INBOX_FAILED"], ["gross.md"])
        finally:
            big.unlink()


class LongLines(unittest.TestCase):
    def test_a_very_long_line_does_not_stall_the_import(self) -> None:
        for line in ("a" * 20_000 + "!", "a-" * 10_000, "A " + "." * 20_000 + " 3x", "A " + ". " * 10_000 + "x", "| a " * 5_000, " " * 20_000 + "x"):
            t = time.process_time()
            clean_lines(line)
            self.assertLess(time.process_time() - t, 1.0, line[:10])

    def test_a_long_document_does_not_stall_the_import(self) -> None:
        for name, text in (("blank lines", "Text eins." + "\n" * 20_000 + "Ende gut."),
                           ("lists of values", "Raum A 1\nRaum B 2\nRaum C 3\nDer Saal ist zu.\nDie Halle ist offen.\n" * 1_500),
                           ("pages", "\n\f\n".join(f"Seite {n}\nabc" for n in range(1, 1_001))),
                           ("pages without a match", "\n\f\n".join(f"Raum {n * n} frei" for n in range(1, 1_001))),
                           ("wide lines", "\n\f\n".join([" " * 50_000 + "x"] * 3))):
            t = time.process_time()
            clean_lines(text)
            self.assertLess(time.process_time() - t, 3.0, name)

    def test_long_leaders_and_huge_numbers(self) -> None:
        body = "\n1. Zweck\nDie Ordnung schützt die Tiere.\n2. Haftung\nEltern haften.\n3. Schluss\nEnde.\n"
        toc = "Inhalt\n" + "".join(f"{n}. {t} {'.' * 290} {n + 1}\n" for n, t in enumerate(("Zweck", "Haftung", "Schluss"), start=1))
        self.assertEqual([c["section"] for c in rag.chunk_document(toc + body)[1]], ["§1 Zweck", "§2 Haftung", "§3 Schluss"])
        clean_lines("\n\f\n".join(["Nr. " + "7" * 5_000] * 3))


class NothingGetsLost(unittest.TestCase):
    """What a page shows is in the sections, or the draft names the page."""
    RULE = ("1 Zutritt", "Besucher tragen im gesamten Betrieb einen Ausweis und werden begleitet.")

    def read(self, *pages, fix=lambda data: data) -> rag.Split:
        """pages: functions that draw on a canvas, below a heading and a rule."""
        import io
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen.canvas import Canvas

        buf = io.BytesIO()
        c = Canvas(buf, pagesize=A4, pageCompression=0)
        for draw in pages:
            c.setFont("Helvetica", 11)
            for n, line in enumerate(self.RULE):
                c.drawString(60, 760 - 20 * n, line)
            draw(c)
            c.showPage()
        c.save()
        return rag.parse_upload("Haus.pdf", fix(buf.getvalue()))

    @staticmethod
    def text(split: rag.Split) -> str:
        return "\n".join(f"{c['section']}: {c['content']}" for c in split.chunks)

    @staticmethod
    def form(c, name: str, *lines: tuple[float, float, str], inner: str = "") -> None:
        c.beginForm(name)
        c.setFont("Helvetica", 11)
        for x, y, line in lines:
            c.drawString(x, y, line)
        if inner:
            c.doForm(inner)
        c.endForm()

    def test_text_in_form_objects(self) -> None:
        """Layout programs put footers, drawings and placed pages into form objects."""
        def draw(c) -> None:
            self.form(c, "inner", (60, 640, "Private Kameras sind im Lager nicht erlaubt."))
            self.form(c, "outer", (60, 660, "Fotos macht nur die Betriebsleitung."), inner="inner")
            c.doForm("outer")

        text = self.text(self.read(draw))
        for part in ("Besucher tragen", "nur die Betriebsleitung", "im Lager nicht erlaubt"):
            self.assertIn(part, text)

    def test_a_footer_in_a_form_object_stays_once(self) -> None:
        def page(n: int):
            def draw(c) -> None:
                if n == 1:
                    self.form(c, "foot", (60, 30, "Stand: April 2031"))
                c.doForm("foot")
                c.drawString(480, 30, f"Seite {n} von 4")
                c.drawString(60, 700, f"Regel {'ABCD'[n - 1]} gilt im ganzen Haus.")
            return draw

        text = self.text(self.read(*(page(n) for n in range(1, 5))))
        self.assertEqual(text.count("Stand: April 2031"), 1)
        self.assertNotIn("Seite", text)
        self.assertIn("Regel D gilt", text)

    def test_a_form_object_that_draws_itself(self) -> None:
        def draw(c) -> None:
            self.form(c, "loop", (60, 640, "Private Kameras sind im Lager nicht erlaubt."), inner="other")
            self.form(c, "other", (60, 620, "Fotos macht nur die Betriebsleitung."), inner="loop")
            c.doForm("loop")

        text = self.text(self.read(draw))
        self.assertIn("Besucher tragen", text)
        self.assertIn("im Lager nicht erlaubt", text)

    @staticmethod
    def nameless(data: bytes) -> bytes:
        """The Japanese font of the page no longer says which letters its glyphs are."""
        import re
        data = re.sub(rb"/Registry \(\w+\)", lambda m: b"/Registry (" + b"X" * (len(m[0]) - 12) + b")", data)
        return data.replace(b"/Encoding /UniJIS-UCS2-H", b"/Encoding /Identity-H    ")

    def test_letters_the_file_does_not_tell(self) -> None:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont

        pdfmetrics.registerFont(UnicodeCIDFont("HeiseiMin-W3"))

        def strange(c, x: float, y: float, text: str) -> None:
            c.setFont("HeiseiMin-W3", 11)
            c.drawString(x, y, text)
            c.setFont("Helvetica", 11)

        def words(c) -> None:
            c.drawString(60, 700, "Kameras sind")
            strange(c, 134, 700, "nie")
            c.drawString(172, 700, "im Lager erlaubt.")

        def cell(c) -> None:
            c.grid([50, 200, 300, 550], [560, 590, 620])
            for x, y, t in ((60, 600, "Ort"), (210, 600, "Regel"), (310, 600, "Frist"), (60, 570, "Lager"), (210, 570, "Abholung")):
                c.drawString(x, y, t)
            strange(c, 310, 570, "24")

        def mark(c) -> None:
            for y, rule in ((700, "Kameras sind im Lager verboten."), (680, "Fotos macht nur die Leitung.")):
                strange(c, 60, y, "x")
                c.drawString(80, y, rule)

        split = self.read(words, cell, mark, lambda c: None, fix=self.nameless)
        text = self.text(split)
        self.assertEqual(split.unread, [1, 2, 3])
        self.assertNotIn("cid", text)
        self.assertIn("Kameras sind \ufffd im Lager erlaubt.", text)
        self.assertIn("Ort: Lager | Regel: Abholung | Frist: \ufffd", text)
        self.assertIn("Kameras sind im Lager verboten.", text)
        self.assertEqual(text.count("\ufffd"), 4)  # it could be a digit as well: only a symbol font has list marks
        marks = self.read(mark, fix=lambda data: self.nameless(data).replace(b"HeiseiMin-W3", b"Wingdings-W3"))
        self.assertEqual((marks.unread, self.text(marks).count("\ufffd")), ([], 0))
        fresh_db([])
        out = rag.stage_document(token("L2"), doc_name="Haus.pdf", text=split, min_role="L1")
        self.assertEqual(out["diff"]["unreadablePages"], [1, 2, 3])
        self.assertIn("nicht lesbar: Seite 1, 2, 3", rag.read_db()["audit_logs"][-1]["detail"])

    def test_a_number_that_says_something_is_no_list_mark(self) -> None:
        def text(*lines: str) -> str:
            return " ".join(c["content"] for c in rag.chunk_document("## Haus\n" + "\n".join(lines) + "\n")[1])

        for date in ("04. April 2031", "4. Okt. 2031", "31. 12. 2031", "1. 5. 31", "3. March 2031", "24. Dezember: geschlossen"):
            self.assertIn(date, text("Hausordnung, Fassung 4.0", "", date, "", "Besucher melden sich an."))
        steps = text("1. Schritt: Tor schließen", "2. Schritt: Licht löschen", "", "3. Schritt: Alarm einschalten")
        for step in ("1. Schritt: Tor schließen.", "2. Schritt: Licht löschen.", "3. Schritt: Alarm einschalten."):
            self.assertIn(step, steps)
        self.assertEqual(text("1. Schlüssel abgeben", "2. Marke abgeben"), "Schlüssel abgeben. Marke abgeben.")  # a list as before
        self.assertEqual(text("1. 24 Stunden Frist", "2. 12 Stunden Frist"), "24 Stunden Frist. 12 Stunden Frist.")

    @staticmethod
    def turned(c, x: float, y: float, angle: float, *lines: str) -> None:
        c.saveState()
        c.translate(x, y)
        c.rotate(angle)
        for n, line in enumerate(lines):
            c.drawString(0, -13 * n, line)
        c.restoreState()

    def test_turned_column_heads(self) -> None:
        for angle, x, y in ((90, 0, 645), (-90, -8, 715)):
            def draw(c) -> None:
                c.grid([60, 260, 300, 340], [600, 620, 640, 720])
                self.turned(c, 278 + x, y, angle, "Vertrau-", "lichkeit") if angle > 0 else self.turned(c, 290 + x, y, angle, "Vertrau-", "lichkeit")
                self.turned(c, 325 + x, y, angle, "Integritaet")
                for px, py, t in ((64, 660, "Bedrohung"), (64, 625, "Diebstahl"), (264, 625, "ja"), (304, 625, "nein"), (64, 605, "Brand"), (264, 605, "nein"), (304, 605, "ja")):
                    c.drawString(px, py, t)

            self.assertIn("Bedrohung: Diebstahl | Vertraulichkeit: ja | Integritaet: nein.", self.text(self.read(draw)), angle)

    def test_turned_text_beside_the_page(self) -> None:
        def page(n: int):
            def draw(c) -> None:
                self.turned(c, 30, 300, 90, "Fassung 4 der Betriebsleitung")
                self.turned(c, 200, 300, 45, "ENTWURF")
                self.turned(c, 400, 500, 180, "Notausgang freihalten")
                c.drawString(60, 700, f"Regel {'ABC'[n]} gilt im ganzen Haus.")
            return draw

        text = self.text(self.read(*(page(n) for n in range(3))))
        for part in ("Fassung 4 der Betriebsleitung", "ENTWURF", "Notausgang freihalten"):
            self.assertEqual(text.count(part), 1, part)
        self.assertIn("Regel C gilt im ganzen Haus.", text)

    def test_a_page_that_lies_on_its_side(self) -> None:
        def draw(c) -> None:  # below the upright rule of the test: most of the page is turned
            c.saveState()
            c.translate(560, 60)
            c.rotate(90)
            c.grid([0, 200, 400, 600], [300, 330, 360, 390])
            for y, row in ((370, ("Ort", "Regel fuer Besucher", "Frist der Meldung")), (340, ("Lager Nord", "Zutritt nur mit Ausweis", "24 Stunden")), (310, ("Lager Sued", "Zutritt nur mit Begleitung", "48 Stunden"))):
                for x, t in zip((5, 205, 405), row):
                    c.drawString(x, y, t)
            c.restoreState()

        text = self.text(self.read(draw))
        self.assertIn("Ort: Lager Sued | Regel fuer Besucher: Zutritt nur mit Begleitung | Frist der Meldung: 48 Stunden.", text)
        self.assertIn("Besucher tragen im gesamten Betrieb einen Ausweis", text)

    def test_words_stay_apart_without_blanks_in_the_file(self) -> None:
        """LaTeX writes gaps, no blank characters."""
        from reportlab.pdfbase.pdfmetrics import stringWidth

        def draw(c) -> None:
            c.setFont("Helvetica", 8)
            x = 60.0
            for word in "Private Kameras sind im Lager nicht erlaubt.".split():
                c.drawString(x, 700, word)
                x += stringWidth(word, "Helvetica", 8) + 2.2
            self.form(c, "plan", (60, 600, "Lageplan"))
            c.doForm("plan")

        text = self.text(self.read(draw))
        self.assertIn("Private Kameras sind im Lager nicht erlaubt.", text)
        self.assertIn("Lageplan", text)

    def test_a_negative_font_size_turns_the_letters_back(self) -> None:
        def draw(c) -> None:
            c.saveState()
            c.transform(-1, 0, 0, -1, 60, 700)
            c.setFont("Helvetica", -11)
            c.drawString(0, 0, "Private Kameras sind im Lager nicht erlaubt.")
            c.restoreState()

        self.assertIn("Private Kameras sind im Lager nicht erlaubt.", self.text(self.read(draw)))

    def test_turned_row_labels_stay_in_their_row(self) -> None:
        def draw(c) -> None:
            c.grid([60, 90, 300, 500], [500, 560, 620, 650])
            for x, y, t in ((64, 630, "Art"), (100, 630, "Regel"), (310, 630, "Frist"), (100, 590, "Akten einsperren"), (310, 590, "sofort"),
                            (100, 530, "Akten schreddern"), (310, 530, "10 Jahre")):
                c.drawString(x, y, t)
            self.turned(c, 80, 563, 90, "Verschluss")
            self.turned(c, 80, 499, 90, "Vernichtung")

        text = self.text(self.read(draw))
        self.assertIn("Art: Verschluss | Regel: Akten einsperren", text)
        self.assertIn("Art: Vernichtung | Regel: Akten schreddern", text)

    def test_turned_margin_text_leaves_the_page_edges_alone(self) -> None:
        def page(n: int):
            def draw(c) -> None:
                for k in range(8):
                    c.drawString(60, 700 - 34 * k, f"Punkt {'ABCDEFGH'[k]} auf Blatt {'ABCD'[n]} gilt im ganzen")
                    c.drawString(60, 688 - 34 * k, "Haus und auf dem Hof.")
                c.drawString(60, 400, "Die Leitung sorgt fuer die Umset-" if n == 3 else "Das gilt immer.")
                self.turned(c, 30, 300, 90, "Bereich " + ("Lager", "Tor", "Halle", "Hof")[n])
                c.drawString(60, 30, "Hausordnung")
                c.drawString(500, 30, str(n + 1))
            return draw

        def last(c) -> None:
            c.drawString(60, 700, "Ende.")

        text = self.text(self.read(*(page(n) for n in range(4)), last))
        self.assertEqual(text.count("Hausordnung"), 1)
        for part in ("Bereich Lager", "Bereich Tor", "Bereich Halle", "Bereich Hof"):
            self.assertEqual(text.count(part), 1, part)
        self.assertNotIn("Umset- Bereich", text)

    def test_a_form_with_a_shifted_box_is_read(self) -> None:
        def draw(c) -> None:
            c.beginForm("foot", -60, -30, 300, 50)
            c.setFont("Helvetica", 11)
            c.drawString(200, 20, "Stand: April 2031")
            c.endForm()
            c.doForm("foot")

        self.assertIn("Stand: April 2031", self.text(self.read(draw)))

    def test_a_turned_margin_tab_is_no_heading(self) -> None:
        def draw(c) -> None:
            for k in range(6):
                c.drawString(60, 700 - 40 * k, f"Regel {'ABCDEF'[k]} gilt im ganzen Haus.")
            self.turned(c, 30, 300, 90, "7 Entsorgung")

        split = self.read(draw)
        self.assertEqual({c["section"] for c in split.chunks}, {"\u00a71 Zutritt"})
        self.assertIn("7 Entsorgung", self.text(split))

    def test_a_turned_stamp_on_two_pages_stays_on_both(self) -> None:
        def page(stamp: bool):
            def draw(c) -> None:
                c.drawString(60, 700, "Diese Regel gilt im ganzen Haus.")
                if stamp:
                    self.turned(c, 30, 300, 90, "Aufgehoben")
            return draw

        self.assertEqual(self.text(self.read(*(page(n in (1, 3)) for n in range(5)))).count("Aufgehoben"), 2)

    def test_spaced_letters_stay_a_word(self) -> None:
        """One line needs small gaps between its words, another has wide gaps between its letters."""
        from reportlab.pdfbase.pdfmetrics import stringWidth

        def draw(c) -> None:
            c.setFont("Helvetica", 8)
            x = 60.0
            for word in "Private Kameras sind im Lager nicht erlaubt.".split():
                c.drawString(x, 700, word)
                x += stringWidth(word, "Helvetica", 8) + 2.2
            c.setFont("Helvetica", 11)
            c.drawString(60, 660, "Frist 24 Stunden", charSpace=2)
            self.form(c, "plan", (60, 600, "Lageplan"))
            c.doForm("plan")

        text = self.text(self.read(draw))
        self.assertIn("Private Kameras sind im Lager nicht erlaubt.", text)
        self.assertIn("Frist 24 Stunden", text)

    @staticmethod
    def packed(c, x: float, y: float, line: str, size: float = 8, gap: float = 0.28) -> None:
        """Text as LaTeX writes it: gaps between the words (gap × font size), no blank characters. "~" is a thin space."""
        from reportlab.pdfbase.pdfmetrics import stringWidth

        c.setFont("Helvetica", size)
        for word in line.split():
            for n, part in enumerate(word.split("~")):
                x += 0.167 * size if n else 0
                c.drawString(x, y, part)
                x += stringWidth(part, "Helvetica", size)
            x += gap * size
        c.setFont("Helvetica", 11)

    def test_small_print_without_blanks(self) -> None:
        lines = ("Private Kameras sind im Lager nicht erlaubt.", "Die Meldung nach ISO27001 erfolgt binnen 24 Stunden an Stufe 3.",
                 "Der Betrag von 10~000 Euro gilt bei 30 % Verzug.", "Endgeraeteverschluesselung ist Pflicht.")

        def prose(c) -> None:
            for n, line in enumerate(lines):
                self.packed(c, 60, 700 - 10 * n, line)

        def table(c) -> None:
            c.grid([50, 200, 400], [560, 590, 620])
            for x, y, t in ((60, 600, "Art der Meldung"), (210, 600, "Frist der Meldung"), (60, 570, "Verlust eines Ausweises"), (210, 570, "24 Stunden am Tag")):
                self.packed(c, x, y, t)
            self.packed(c, 60, 500, "Unter der Tabelle steht noch ein Satz.")

        def columns(c) -> None:
            for n in range(8):
                self.packed(c, 60, 700 - 10 * n, f"Regel {'ABCDEFGH'[n]} gilt im Lager und am Tor")
                self.packed(c, 320, 700 - 10 * n, f"Punkt {'ABCDEFGH'[n]} gilt im Hof und am Zaun")

        text = self.text(self.read(prose))
        for part in (lines[0], lines[1], "Euro gilt bei 30 % Verzug.", lines[3]):
            self.assertIn(part, text)
        self.assertIn("10000 Euro", text.replace("10 000", "10000"))
        text = self.text(self.read(table))
        self.assertIn("Verlust eines Ausweises: 24 Stunden am Tag.", text)
        self.assertIn("Unter der Tabelle steht noch ein Satz.", text)
        text = self.text(self.read(columns))
        self.assertIn("Regel C gilt im Lager und am Tor Regel D", text)
        self.assertIn("Punkt C gilt im Hof und am Zaun", text)

    def test_whole_words_stay_whole(self) -> None:
        def draw(c) -> None:
            c.setFont("Helvetica", 8)
            for n, (line, space) in enumerate((("RAUCHEN VERBOTEN", 1.6), ("Frist 24 Stunden", 1.6), ("ISO27001 und A.8.12", 0.8), ("Betrag 1.250.000 Euro", 1.2))):
                c.drawString(60, 700 - 14 * n, line, charSpace=space)
            self.packed(c, 60, 620, "Private Kameras sind im Lager nicht erlaubt.")

        text = self.text(self.read(draw))
        for part in ("RAUCHEN VERBOTEN", "Frist 24 Stunden", "ISO27001 und A.8.12", "Betrag 1.250.000 Euro", "Private Kameras sind im Lager nicht erlaubt."):
            self.assertIn(part, text)

    def test_numbers_side_by_side_stay_apart(self) -> None:
        def draw(c) -> None:
            self.packed(c, 60, 700, "Stufe 3 24 Stunden, sonst AES-256 24 Stunden lang.", gap=0.18)
            self.form(c, "plan", (60, 600, "Lageplan"))
            c.doForm("plan")

        text = self.text(self.read(draw))
        self.assertIn("Stufe 3 24 Stunden, sonst AES-256 24 Stunden lang.", text)

    def test_spaced_print_beside_packed_print(self) -> None:
        def draw(c) -> None:
            x = 60.0
            for word, space in (("binnen", 0), ("24", 1.6), ("Stunden", 0), ("an", 0), ("Stufe", 1.6), ("drei", 0)):  # 8 pt, no blanks
                c.setFont("Helvetica", 8)
                c.drawString(x, 700, word, charSpace=space)
                x += c.stringWidth(word, "Helvetica", 8) + space * len(word) + 2.8 - space
            c.setFont("Helvetica", 28)
            c.drawString(60, 640, "RAUCHEN VERBOTEN", charSpace=3.4)
            self.form(c, "plan", (60, 600, "Lageplan"))
            c.doForm("plan")

        text = self.text(self.read(draw))
        self.assertIn("RAUCHEN VERBOTEN", text)
        self.assertNotIn("S t u", text)
        self.assertNotIn("2 4", text)

    def test_a_damaged_page_does_not_stop_the_import(self) -> None:
        def table(c) -> None:
            c.grid([50, 200, 400], [560, 590, 620])
            for x, y, t in ((60, 600, "Ort"), (210, 600, "Frist"), (60, 570, "Lager"), (210, 570, "24 Stunden")):
                c.drawString(x, y, t)

        files: list[bytes] = []
        self.read(table, fix=lambda data: files.append(data) or data)
        with mock.patch("pypdf._page.PageObject.extract_text", side_effect=ValueError("damaged")):
            self.assertIn("| Lager | 24 Stunden |", parse_document("Haus.pdf", files[0]))
