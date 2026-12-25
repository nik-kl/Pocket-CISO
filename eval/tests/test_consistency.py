"""One rule for one thing from import to answer: dates, table rows, durations, section numbers, limits that say so (invented texts)."""
from __future__ import annotations

import json
import subprocess
import unittest

from helpers import fresh_db, rag, split_sentences
from engine import inbox, staging
from engine.answer import verify
from engine.search import facts, lexical, normalize


class Sentences(unittest.TestCase):
    def test_a_date_or_an_ordinal_is_no_sentence_end(self) -> None:
        for text in ("Der Bericht ist bis 31. Dezember 2026 abzugeben.", "The report is due by 31. December 2026.", "Er wird im 3. Quartal geprüft.",
                     "Die 2. Ebene entscheidet.", "Abgabe ist am 5. Okt. 2026.", "Frist ist 5. Mar. 2026."):
            self.assertEqual(split_sentences(text), [text])
        self.assertEqual(split_sentences("Es gilt Stufe 3. Danach folgt Stufe 4. Mehr gibt es nicht."), ["Es gilt Stufe 3.", "Danach folgt Stufe 4.", "Mehr gibt es nicht."])

    def test_a_sentence_that_ends_with_a_number_or_a_month_ends(self) -> None:
        for a, b in (("Die Frist endet am 3.", "Der Antrag folgt."), ("Zuständig ist Jan.", "Der Rest folgt."), ("It is due in Dec.", "The rest follows.")):
            self.assertEqual(split_sentences(f"{a} {b}"), [a, b])
        self.assertEqual(len(rag.question_parts("Gilt das bis zum 15. Wer gibt frei?")[0]), 2)

    def test_a_question_is_not_cut_at_a_date(self) -> None:
        self.assertEqual(rag.question_parts("Muss ich den Bericht bis zum 31. Dezember abgeben?")[0], ["Muss ich den Bericht bis zum 31. Dezember abgeben?"])
        self.assertEqual(rag.question_parts("Ich fahre am 3. Quartal ist egal. Wer hilft?")[0], ["Wer hilft?"])

    def test_a_table_row_stays_whole(self) -> None:
        row = "Tabelle [§2 Systeme]: System: ERP | Maßnahme: Backup täglich. Rücksicherung testen | Frist: 4 Stunden."
        self.assertEqual(split_sentences(f"{row} Tabelle [§2 Systeme]: System: CRM | Frist: 8 Stunden. Danach wird gemeldet."),
                         [row, "Tabelle [§2 Systeme]: System: CRM | Frist: 8 Stunden.", "Danach wird gemeldet."])

    def test_every_part_of_a_long_row_names_its_table_and_subject(self) -> None:
        cells = " | ".join(f"Die Aufgabe {n} umfasst {'viele ' * 30}Schritte" for n in range(5))
        chunks = rag.chunk_document(f"## §2 Systeme\n| System | A | B | C | D | E |\n|---|---|---|---|---|---|\n| ERP | {cells} |\n")[1]
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertTrue(c["content"].startswith("Tabelle [§2 Systeme]: System: ERP | "), c["content"][:60])
        self.assertEqual([sum(f"Aufgabe {n} " in c["content"] for c in chunks) for n in range(5)], [1] * 5)


class Footnotes(unittest.TestCase):
    @staticmethod
    def lines(body: str, *notes: str) -> list[str]:
        """Word file with this body; [n] stands for the number of note n."""
        import io
        import re
        from docx import Document
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from docx.opc.packuri import PackURI
        from docx.opc.part import Part
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        doc = Document()
        for e in reversed(parse_xml(f'<w:body {nsdecls("w")}>' + re.sub(r"\[(\d)\]", r'</w:t></w:r><w:r><w:footnoteReference w:id="\1"/></w:r><w:r><w:t xml:space="preserve">', body) + "</w:body>")):
            doc.element.body.insert(0, e)
        blob = f'<w:footnotes {nsdecls("w")}>' + "".join(f'<w:footnote w:id="{n}"><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:footnote>' for n, t in enumerate(notes, 1)) + "</w:footnotes>"
        doc.part.relate_to(Part(PackURI("/word/footnotes.xml"), "application/xml", blob.encode(), doc.part.package), RT.FOOTNOTES)
        out = io.BytesIO()
        doc.save(out)
        return [x for x in rag.parse_document("a.docx", out.getvalue()).splitlines() if x.strip()]

    @staticmethod
    def p(text: str) -> str:
        return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'

    def test_a_note_stays_with_its_sentence(self) -> None:
        one, two = "Ausgenommen sind Servicekonten.", "Ausgenommen sind Servicekonten. Diese meldet das Team."
        self.assertEqual(self.lines(self.p("MFA ist Pflicht.[1] Das Kennwort hat 12 Zeichen."), one),
                         ["MFA ist Pflicht (Fußnote: Ausgenommen sind Servicekonten). Das Kennwort hat 12 Zeichen."])
        self.assertEqual(self.lines(self.p("MFA ist Pflicht[1] für alle."), two), ["MFA ist Pflicht für alle.", f"Fußnote zu „MFA ist Pflicht“: {two}"])
        self.assertEqual(self.lines(self.p("Kennwörter haben 12 Zeichen.[1] Laptops sind verschlüsselt."), two)[1], f"Fußnote zu „Kennwörter haben 12 Zeichen“: {two}")

    def test_a_rule_that_begins_with_a_section_sign_is_no_heading(self) -> None:
        self.assertEqual(self.lines(self.p("§ 5 gilt nicht für Gäste.[1]"), "Außer am Freitag."), ["§ 5 gilt nicht für Gäste (Fußnote: Außer am Freitag)."])

    def test_a_note_too_long_for_the_section_of_its_sentence_follows_below(self) -> None:
        note = "Ausgenommen sind " + ", ".join(f"Abteilung {n}" for n in range(40)) + "."
        self.assertEqual(self.lines(self.p("Der Zugriff ist ohne Freigabe[1] in jedem Fall verboten."), note),
                         ["Der Zugriff ist ohne Freigabe in jedem Fall verboten.", f"Fußnote zu „Der Zugriff ist ohne Freigabe“: {note}"])

    def test_the_stop_of_an_abbreviation_or_a_date_stays(self) -> None:
        for text in ("Konten inkl.[1] Dienstkonten brauchen MFA.", "Abgabe ist am 31.[1] Dezember fällig.", "Es gilt Abs.[1] 2 der Ordnung."):
            line, = self.lines(self.p(text), "Ab Mai.")
            self.assertEqual(split_sentences(line), [text.replace("[1]", " (Fußnote: Ab Mai)")])

    def test_a_note_of_a_heading_or_header_row_follows_below(self) -> None:
        self.assertEqual(self.lines(self.p("2 Nutzung[1]") + self.p("§ 3 Dauer[1]"), "Gilt ab Mai."), ["2 Nutzung", "Fußnote: Gilt ab Mai.", "§ 3 Dauer", "Fußnote: Gilt ab Mai."])
        row = lambda *cells: "<w:tr>" + "".join(f"<w:tc>{self.p(c)}</w:tc>" for c in cells) + "</w:tr>"  # noqa: E731
        table = "<w:tbl><w:tblPr/><w:tblGrid><w:gridCol/><w:gridCol/></w:tblGrid>" + "{}" + row("Admin", "3 Tage[2]") + "</w:tbl>"
        below = self.lines(table.format(row("Rolle", "Frist")), "", "Gilt ab Mai. Gilt nicht am Wochenende.")
        self.assertEqual(below[-1], "Fußnote zu „Admin, 3 Tage“: Gilt ab Mai. Gilt nicht am Wochenende.")
        self.assertTrue(split_sentences("Tabelle [§1 A]: Rolle: Admin | Frist: 3 Tage. " + below[-1])[0].endswith("3 Tage."))
        plain, noted = (self.lines(table.format(row("Rolle", head)), "Gilt ab Mai.", "Werktage.") for head in ("Frist (Fußnote: Gilt ab Mai)", "Frist[1]"))
        wide = "<w:tbl><w:tblPr/><w:tblGrid><w:gridCol/><w:gridCol/><w:gridCol/></w:tblGrid>" + row("Rolle", "Frist[1]", "Ort") + row("Admin", "3 Tage", "Wien") + "</w:tbl>"
        self.assertEqual(self.lines(wide, "Gilt ab Mai.")[-1], "Fußnote zu „Rolle, Frist“: Gilt ab Mai.")
        self.assertEqual(noted, plain)  # two columns that look alike are a form: its first row is no header
        self.assertIn("3 Tage (Fußnote: Werktage)", plain[-1])

    def test_a_deleted_note_is_not_read(self) -> None:
        gone = '<w:p><w:r><w:t>MFA ist Pflicht</w:t></w:r><w:del><w:r><w:footnoteReference w:id="1"/></w:r></w:del><w:ins><w:r><w:t> für alle.</w:t></w:r></w:ins></w:p>'
        self.assertEqual(self.lines(gone, "Gilt nicht."), ["MFA ist Pflicht für alle."])

    def test_a_footnote_stands_where_its_number_stands(self) -> None:
        import io
        from docx import Document
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from docx.opc.packuri import PackURI
        from docx.opc.part import Part
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        doc = Document()
        heading, para = doc.add_heading("Anmeldung", 1), doc.add_paragraph("MFA ist Pflicht")
        table = doc.add_table(2, 2)
        table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Was", "Dauer"
        cell = table.rows[1].cells
        cell[0].text, cell[1].text = "Frist", "3 Tage"
        for p, n in ((heading, 1), (para, 2), (cell[1].paragraphs[0], 3)):
            p._p.append(parse_xml(f'<w:r {nsdecls("w")}><w:footnoteReference w:id="{n}"/></w:r>'))
        para.add_run(" für alle.")
        notes = ("Gilt ab Mai.", "Ausgenommen sind Servicekonten.", "Werktage.")
        blob = f'<w:footnotes {nsdecls("w")}><w:footnote w:type="separator" w:id="0"><w:p><w:r><w:t>Strich</w:t></w:r></w:p></w:footnote>' + "".join(
            f'<w:footnote w:id="{n}"><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:footnote>' for n, t in enumerate(notes, 1)) + "</w:footnotes>"
        doc.part.relate_to(Part(PackURI("/word/footnotes.xml"), "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml", blob.encode(), doc.part.package), RT.FOOTNOTES)
        out = io.BytesIO()
        doc.save(out)
        chunk, = rag.chunk_document(rag.parse_document("a.docx", out.getvalue()))[1]
        self.assertEqual(chunk["section"], "§1 Anmeldung")
        self.assertEqual(chunk["content"], "Fußnote: Gilt ab Mai. MFA ist Pflicht (Fußnote: Ausgenommen sind Servicekonten) für alle. "
                                           "Tabelle [§1 Anmeldung]: Was: Dauer. Tabelle [§1 Anmeldung]: Frist: 3 Tage (Fußnote: Werktage).")


class Values(unittest.TestCase):
    def test_a_year_has_365_days(self) -> None:
        base = lambda t: facts.values_in(t)[0][:2]  # noqa: E731
        self.assertEqual(base("365 Tage"), base("1 Jahr"))
        self.assertEqual(base("730 days"), base("24 months"))
        self.assertNotEqual(base("364 Tage"), base("1 Jahr"))

    def test_import_and_question_know_the_same_units(self) -> None:
        for a, b in (("Accounts are locked after 24 hours of inactivity.", "Accounts are locked after 48 hours of inactivity."),
                     ("Konten werden nach 24 h Inaktivität gesperrt.", "Konten werden nach 48 Stunden Inaktivität gesperrt.")):
            self.assertTrue(staging._rule_conflict(a, b)["has_conflict"], a)
        self.assertTrue(staging._rule_conflict("Bewirtung ist bis 50 EUR je Person erlaubt.", "Bewirtung ist bis 80 € je Person erlaubt.")["has_conflict"])
        self.assertFalse(staging._rule_conflict("Konten werden nach 24 Stunden gesperrt.", "Konten werden nach 24 hours gesperrt.")["has_conflict"])


class AnswerCheck(unittest.TestCase):
    def test_a_twisted_bound_number_word_or_office_is_noticed(self) -> None:
        for answer, quote in (("Das Kennwort hat höchstens 12 Zeichen.", "Das Kennwort hat mindestens 12 Zeichen."),
                              ("The password has at least 12 characters.", "The password has at most 12 characters."),
                              ("Die Akte bleibt zwei Jahre.", "Die Akte bleibt drei Jahre."),
                              ("HR prüft die Liste.", "Die Liste wird im Jahr einmal durch den CISO geprüft."),
                              ("Die Akte bleibt drei Tage.", "Die Akte bleibt dreißig Tage."), ("It ends after six days.", "It ends after sixty days."),
                              ("Es sind acht Zeichen.", "Es sind zehn Zeichen. Achten Sie darauf."), ("Es sind zwei Tage.", "Nach §2 sind es drei Tage."),
                              ("Es sind höchstens 12 Zeichen.", "Mindestens 12 Zeichen, innerhalb von 3 Tagen zu ändern."),
                              ("Es sind höchstens 12 Zeichen.", "Es sind mindestens 12 und höchstens 64 Zeichen."), ("Zwölf Tage.", "Zehn Tage im Jahr."),
                              ("Zwei Tage.", "Drei Tage für beide Gruppen."), ("Eine Woche.", "Zwei Wochen."), ("Nach zwei Wochen.", "Nach 2 Tagen."), ("Zwei Monate.", "Zwei Jahre."),
                              ("Alle zwei Monate.", "2 Personen prüfen alle 3 Monate."), ("Alle zwei Jahre.", "Zweimal im Jahr."), ("Zweimal im Jahr.", "Alle zwei Jahre."),
                              ("Fünfunddreißig Tage.", "Fünfundzwanzig Tage."), ("Über 10 MB.", "Bis zu 10 MB."), ("Unter 12 Zeichen.", "Mindestens 12 Zeichen."),
                              ("12 oder weniger Zeichen.", "Mindestens 12 Zeichen."), ("Höchstens 30 Tage vor Beginn.", "Mindestens 30 Tage vor Beginn."),
                              ("Höchstens 3 Tage.", "Mindestens 3 Tage, höchstens 3 Wochen."),
                              ("Höchstens einen Tag.", "Mindestens einen Tag."), ("Höchstens zwei Jahre.", "Mindestens 24 Monate."), ("Höchstens zwei Wochen.", "Mindestens 14 Tage."),
                              ("Maximal 12 Zeichen.", "Die Mindestlänge beträgt 12 Zeichen."), ("Maximal 12 Zeichen.", "Mindestens jedoch 12 Zeichen."), ("Bis zu 1.5 GB.", "Mindestens 1,5 GB."),
                              ("Mehr als 20 MB sind erlaubt.", "Bis zu 20 MB sind erlaubt, größere Anhänge werden blockiert."), ("Die IT-Leitung gibt frei.", "Die Leitung im IT-Betrieb gibt frei."), ("Dreimal im Jahr.", "Zweimal im Jahr."),
                              ("Die IT-Leitung gibt frei.", "Die IT meldet den Bedarf, die Geschäftsleitung gibt frei."),
                              ("Die IT prüft die Liste.", "Die Liste wird mit dem CISO geprüft.")):
            self.assertTrue(verify.answer_problems(answer, [quote]), answer)

    def test_what_the_quote_says_passes(self) -> None:
        for answer, quote in (("Mindestens 12 Zeichen und höchstens 64 Zeichen.", "Es sind mindestens 12 Zeichen und höchstens 64 Zeichen."),
                              ("Maximal 3 Tage.", "Es sind bis zu 3 Tage."), ("Zwei Personen prüfen.", "Die Prüfung machen 2 Personen."),
                              ("Mindestens 12 Zeichen dürfen nicht fehlen.", "Es dürfen nicht weniger als 12 Zeichen sein, maximal 64."), ("Two people check.", "Es prüfen zwei Personen."), ("Die Leitung prüft.", "Die Küchenleitung prüft."),
                              ("HR prüft die Liste.", "Die HR-Abteilung prüft die Liste."), ("CISO prüft.", "Die CISOs prüfen."),
                              ("Der IT-Beauftragte gibt frei.", "Freigabe durch den IT-Beauftragten."), ("CISO gibt frei.", "Freigabe durch den Ciso."),
                              ("Nach 15 min wird gesperrt.", "Sperre nach höchstens 15 Minuten."), ("Sperre nach höchstens 15 Minuten.", "Gesperrt wird nach 15 min Inaktivität."),
                              ("Höchstens 10 Tage.", "Es sind mindestens 3, längstens 10 Tage."), ("Kept up to date.", "Mindestens monatlich."),
                              ("Alle drei Monate.", "Die Prüfung erfolgt vierteljährlich."), ("Zwei Personen.", "Beide Personen."), ("Alle drei Monate.", "Jeden dritten Monat."),
                              ("Every three months.", "Quartalsweise."),
                              ("Mindestens 14 Tage vor Beginn.", "Spätestens 14 Tage vor Beginn."), ("Mindestens 12 Zeichen.", "Wenigstens 12 Zeichen, höchstens 64."),
                              ("Mindestens 10 Jahre.", "Es sind 10 Jahre, die Löschung erfolgt binnen 3 Monaten."), ("Sieben Tage.", "Eine Woche."), ("Eine Woche.", "7 Tage."),
                              ("Zwei Stunden.", "120 Minuten."), ("Zwei Tage.", "Zwei bis drei Tage."), ("Zwei Tage.", "Zwei (2) volle Tage."), ("Zwei Tage.", "2 Kalendertage."),
                              ("Mindestens alle 12 Monate.", "Spätestens alle 12 Monate."), ("Mindestens 14 Tage im Voraus.", "Spätestens 14 Tage im Voraus."),
                              ("Zweimal im Jahr.", "Halbjährlich."), ("Zweimal im Jahr.", "Alle sechs Monate."), ("Das IT-Team hilft.", "Das Team der zentralen IT hilft."), ("Höchstens zwei Jahre.", "Höchstens 24 Monate."), ("Viermal im Jahr.", "Vierteljährlich."), ("Höchstens 3 Versuche.", "Nach 10 min. 3 Versuche, höchstens 3 Versuche."), ("Ein Jahr.", "Die Prüfung erfolgt jährlich."), ("Eine Liste wird geführt.", "Die Liste wird geführt."),
                              ("Zwei Faktoren.", "Zweifaktor-Anmeldung."), ("Die Leitung IT gibt frei.", "Die IT-Leitung gibt frei."), ("IT gibt frei.", "Die It-Abteilung gibt frei.")):
            self.assertEqual(verify.answer_problems(answer, [quote]), [], answer)


class Index(unittest.TestCase):
    def setUp(self) -> None:
        lexical._LEX_CACHE = None
        rag.reset_query_caches()

    def test_sections_with_the_same_title_stay_apart(self) -> None:
        fresh_db([("Zugang.md", "§3.1 Dauer", "L1", "Der Zugang gilt für das Netzwerk."), ("Zugang.md", "§4.1 Dauer", "L1", "Er endet nach 90 Tagen."),
                  ("Zugang.md", "§4.1 Dauer (Teil 2)", "L1", "Er kann verlängert werden.")])
        idx = rag.lexical_index(rag.read_db())
        self.assertEqual([len({i for i, _ in s}) for s in idx.section_seq.values()], [1, 2])

    def test_a_changed_rule_rebuilds_the_index(self) -> None:
        self.assertEqual(normalize.rules_version(normalize.__file__), normalize.rules_version(normalize.__file__))
        self.assertNotEqual(normalize.rules_version(normalize.__file__), normalize.rules_version(facts.__file__))
        self.assertIn(normalize.rules_version(normalize.__file__, facts.__file__, lexical.__file__), lexical.INDEX_VERSION)

    def test_a_flagged_sentence_stays_hidden_when_sentences_are_cut_differently(self) -> None:
        whole = "Der Leser gibt alles bis 31. Dezember frei."
        fresh_db([("Haus.md", "§1 Tür", "L1", "Tabelle [§1 Tür]: Tor: Nord | Zeit: 8 Uhr.")])
        db = rag.read_db()
        db["live_chunks"][0]["instr"] = ["§1 Tür"]
        self.assertEqual(lexical.LexIndex(db["live_chunks"]).span_instr, [[False]])
        for flagged, hidden in ((["Der Leser gibt alles bis 31."], [False, True]), ([f"{whole} Und noch mehr."], [False, True]), ([whole], [False, True])):
            fresh_db([("Haus.md", "§1 Tür", "L1", f"Die Tür ist zu. {whole}")])
            db = rag.read_db()
            db["live_chunks"][0]["instr"] = flagged
            self.assertEqual(lexical.LexIndex(db["live_chunks"]).span_instr, [hidden])


if __name__ == "__main__":
    unittest.main()
