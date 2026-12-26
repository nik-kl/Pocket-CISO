"""One rule for one thing from import to answer: dates, table rows, durations, section numbers, limits that say so (invented texts)."""
from __future__ import annotations

import json
import time
import unittest
from unittest import mock

from helpers import fresh_db, rag, split_sentences, stub_llm, decide, token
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

    def test_two_documents_differ_in_number_date_and_version_without_a_conflict(self) -> None:
        head = "Dokument-Nr.: NWL-ISMS-RL-{} | Version: {} | Stand: {} | Verantwortlich: IT-Leitung | Klassifizierung: INTERN."
        self.assertFalse(staging._rule_conflict(head.format("004", "1.4", "10.06.2025"), head.format("012", "2.3", "8 April 2024"))["has_conflict"])
        self.assertFalse(staging._rule_conflict("Diese Richtlinie ersetzt Version 1.3 (§ 9 Zugriff).", "Diese Richtlinie ersetzt Version 3.1 (§ 12 Zugriff).")["has_conflict"])
        for text, x, y in (("Die Regel steht in Kapitel {} zum Zugriff.", "4", "7"), ("Siehe Abschnitt {} Zugriff.", "4.2", "5.1"), ("Zugriff nach Nr. {} der Liste.", "4", "9"),
                           ("Die Richtlinie gilt ab {}.", "1. Mai", "8. Juni"), ("Die Richtlinie gilt seit {}.", "2024", "2025"), ("See page {} of the access policy.", "3", "5"),
                           ("Die Richtlinie RL-{} regelt Zugriffe.", "12", "14"), ("Diese Richtlinie folgt ISO {}.", "27001", "22301")):
            self.assertFalse(staging._rule_conflict(text.format(x), text.format(y))["has_conflict"], text)

    def test_a_number_without_a_unit_is_compared_by_the_word_beside_it(self) -> None:
        for text, x, y, word in (("Webdienste nutzen mindestens TLS {} zur Verschlüsselung.", "1.2", "1.3", "TLS"), ("Datenträger werden mit AES-{} verschlüsselt.", "128", "256", "AES"),
                                 ("Die Freigabe erteilen {} Personen gemeinsam.", "2", "3", "Personen"), ("Shared rooms are released by {} persons together.", "2", "3", "persons"),
                                 ("Die PIN der Karte ist {}-stellig.", "12", "14", ""), ("Erlaubt sind {} aktive Sitzungen je Konto.", "3", "5", "Sitzungen"),
                                 ("Der Serverraum gehört zu Stufe {}.", "2", "3", "Stufe"), ("Kundendaten gehören zur Klasse {}.", "1", "2", "Klasse"), ("Anzahl der Prüfer: {}", "2", "4", "Prüfer"),
                                 ("Die Freigabe erteilen {} Personen innerhalb von 3 Tagen.", "2", "4", "Personen")):
            out = staging._rule_conflict(text.format(x), text.format(y))
            self.assertTrue(out["has_conflict"], text)
            self.assertIn(f"neu {x} ↔ bestehend {y} ({word}", out["explanation"])
        self.assertFalse(staging._rule_conflict("Die Freigabe erteilen 2 Personen.", "Die Freigabe erteilen 2 Personen und 1 Prüfer.")["has_conflict"])

    def test_import_and_question_know_the_same_units(self) -> None:
        for a, b in (("Accounts are locked after 24 hours of inactivity.", "Accounts are locked after 48 hours of inactivity."),
                     ("Konten werden nach 24 h Inaktivität gesperrt.", "Konten werden nach 48 Stunden Inaktivität gesperrt.")):
            self.assertTrue(staging._rule_conflict(a, b)["has_conflict"], a)
        self.assertTrue(staging._rule_conflict("Bewirtung ist bis 50 EUR je Person erlaubt.", "Bewirtung ist bis 80 € je Person erlaubt.")["has_conflict"])
        self.assertFalse(staging._rule_conflict("Konten werden nach 24 Stunden gesperrt.", "Konten werden nach 24 hours gesperrt.")["has_conflict"])


class AnswerCheck(unittest.TestCase):
    def test_a_period_is_no_frequency_and_a_verb_no_link_to_a_role(self) -> None:
        for answer, quote in (("Das Audit findet zweimal im Jahr statt.", "Das Audit findet jährlich statt, Mängel sind innerhalb von 6 Monaten zu beheben."),
                              ("Geprüft wird viermal im Jahr.", "Geprüft wird jährlich, Berichte werden drei Monate aufbewahrt."),
                              ("Der IT-Leiter informiert den Betrieb.", "Die Leiter informieren IT und Betrieb."), ("Die IT-Leitung entscheidet.", "Die Leitung der externen IT entscheidet.")):
            with self.subTest(answer):
                self.assertTrue(verify.answer_problems(answer, [quote]))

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
                              ("Zweimal im Jahr.", "Halbjährlich."), ("Zweimal im Jahr.", "Alle sechs Monate."), ("Höchstens zwei Jahre.", "Höchstens 24 Monate."), ("Viermal im Jahr.", "Vierteljährlich."), ("Höchstens 3 Versuche.", "Nach 10 min. 3 Versuche, höchstens 3 Versuche."), ("Ein Jahr.", "Die Prüfung erfolgt jährlich."), ("Eine Liste wird geführt.", "Die Liste wird geführt."),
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


class NewVersion(unittest.TestCase):
    def setUp(self) -> None:
        lexical._LEX_CACHE = None
        rag.reset_query_caches()

    def test_a_new_heading_over_the_same_text_is_a_change(self) -> None:
        fresh_db([("Mail.md", "§4 Erlaubt", "L1", "Private Mails über das Dienstkonto.")])
        out = rag.stage_document(token("L3"), doc_name="Mail.md", text="## §4 Verboten\nPrivate Mails über das Dienstkonto.\n")
        self.assertEqual([(h["oldSection"], h["section"]) for h in out["diff"]["hunks"]], [("§4 Erlaubt", "§4 Verboten")])
        self.assertIn("1 nur Überschrift geändert", out["diff"]["summary"])
        rag.approve_diff(token("L3"), out["diff"]["id"])
        self.assertEqual([c["section"] for c in rag.read_db()["live_chunks"]], ["§4 Verboten"])
        with self.assertRaises(rag.ApiError) as ctx:
            rag.stage_document(token("L3"), doc_name="Mail.md", text="## §4 Verboten\nPrivate Mails über das Dienstkonto.\n")
        self.assertEqual(ctx.exception.code, "NO_CHANGES")

    def test_a_version_that_only_drops_a_section_is_a_change(self) -> None:
        fresh_db([("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail.md", "§2 Weitergabe", "L1", "Weitergabe ist erlaubt.")])
        out = rag.stage_document(token("L3"), doc_name="Mail.md", text="## §1 Zugang\nDer Zugang ist frei.\n")
        self.assertEqual((len(out["diff"]["hunks"]), len(out["diff"]["removedChunkIds"])), (0, 1))
        rag.approve_diff(token("L3"), out["diff"]["id"], min_role="L1")
        self.assertEqual([c["section"] for c in rag.read_db()["live_chunks"]], ["§1 Zugang"])

    def test_a_similar_name_ends_nothing_and_a_dropped_section_is_named(self) -> None:
        both = [("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail.md", "§2 Weitergabe", "L1", "Weitergabe ist erlaubt.")]
        text = "## §1 Zugang\nDer Zugang ist frei.\n"
        fresh_db(both)
        self.assertEqual(rag.stage_document(token("L3"), doc_name="Mail_Auszug.md", text=text)["diff"]["removedChunkIds"], [])
        drop = rag.stage_document(token("L3"), doc_name="Mail.md", text=text)["diff"]
        self.assertIn("1 entfallen", drop["summary"])
        with self.assertRaises(rag.ApiError) as ctx:
            rag.approve_diff(token("L3"), drop["id"], min_role="L9")
        self.assertEqual(ctx.exception.code, "BAD_ROLE")
        other = rag.stage_document(token("L3"), doc_name="Mail.md", text="## §1 Zugang\nDer Zugang ist gesperrt.\n## §2 Weitergabe\nWeitergabe ist erlaubt.\n")["diff"]
        rag.approve_diff(token("L3"), other["id"])
        with self.assertRaises(rag.ApiError) as ctx:
            rag.approve_diff(token("L3"), drop["id"])
        self.assertEqual(ctx.exception.code, "STALE_DIFF")
        self.assertEqual(len(rag.read_db()["live_chunks"]), 2)

    def test_two_drafts_of_one_document_do_not_mix(self) -> None:
        one, two = "## §1 Zugang\nDer Zugang ist {}.\n", "## §2 Weitergabe\nWeitergabe ist {}.\n"
        for a, b in ((one.format("frei"), two.format("erlaubt")), (one.format("gesperrt") + two.format("erlaubt"), one.format("frei") + two.format("verboten"))):
            fresh_db([("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail.md", "§2 Weitergabe", "L1", "Weitergabe ist erlaubt.")])
            first, second = (rag.stage_document(token("L3"), doc_name="Mail.md", text=t)["diff"] for t in (a, b))
            rag.approve_diff(token("L3"), first["id"])
            live = [(c["section"], c["content"]) for c in rag.read_db()["live_chunks"]]
            with self.assertRaises(rag.ApiError) as ctx:
                rag.approve_diff(token("L3"), second["id"])
            self.assertEqual(ctx.exception.code, "STALE_DIFF")
            self.assertEqual([(c["section"], c["content"]) for c in rag.read_db()["live_chunks"]], live)
            self.assertNotEqual(rag.stage_document(token("L3"), doc_name="Mail.md", text=b)["diff"]["id"], second["id"])

    def test_documents_beside_each_other_stay_apart(self) -> None:
        both = [("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail_Anhang.md", "§7 Muster", "L1", "Das Muster liegt bei.")]
        fresh_db(both[:1])
        diff = rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text="## §1 Geltung\nDiese Ordnung betrifft alle Standorte in Wien.\n")["diff"]
        self.assertEqual((diff["removedChunkIds"], [h["oldChunkId"] for h in diff["hunks"]]), ([], [None]))
        fresh_db(both)
        diff = rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text="## §7 Muster\nDas Muster liegt im Archiv.\n")["diff"]
        self.assertEqual(diff["removedChunkIds"], [])
        with self.assertRaises(rag.ApiError) as ctx:
            rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text="## §7 Muster\nNeu.\n", replaces="Mail.md")
        self.assertEqual(ctx.exception.code, "NAME_TAKEN")

    def test_a_whole_document_leaves_nothing_old_under_its_name(self) -> None:
        fresh_db([("Mail.md", "§2 Dauer", "L1", "Mails bleiben 24 Tage."), ("Mail_v2.md", "§2 Dauer", "L1", "Mails bleiben 3 Tage."), ("Mail_v2.md", "§1 Ort", "L1", "Mails liegen in Wien.")])
        diff = rag.stage_document(token("L3"), doc_name="Mail.md", text="## §2 Dauer\nMails bleiben 3 Tage.\n")["diff"]
        rag.approve_diff(token("L3"), diff["id"])
        self.assertEqual([(c["docName"], c["content"]) for c in rag.read_db()["live_chunks"]],
                         [("Mail_v2.md", "Mails bleiben 3 Tage."), ("Mail_v2.md", "Mails liegen in Wien."), ("Mail.md", "Mails bleiben 3 Tage.")])  # one draft replaces one document

    def test_an_unreachable_inbox_is_not_an_empty_one(self) -> None:
        fresh_db([])
        with mock.patch.object(inbox, "INBOX_DIR", inbox.INBOX_DIR / "getrennt" / "laufwerk"), self.assertRaises(rag.ApiError) as ctx:
            rag.sync_watched_inbox(token("L2"))
        self.assertEqual(ctx.exception.code, "INBOX_MISSING")

    def test_a_stale_inbox_draft_is_compared_again_and_a_rejected_one_is_not(self) -> None:
        fresh_db([("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei.")])
        inbox.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        file = inbox.INBOX_DIR / "Mail.md"
        file.write_text("## §1 Zugang\nDer Zugang ist gesperrt.\n", encoding="utf-8")
        self.addCleanup(file.unlink)
        sync = lambda: rag.sync_watched_inbox(token("L3"))["report"]  # noqa: E731
        first = sync()["staged"][0]["diffId"]
        self.assertEqual(sync()["staged"], [])  # still current: stays
        rag.approve_diff(token("L3"), rag.stage_document(token("L3"), doc_name="Mail.md", text="## §1 Zugang\nDer Zugang ist nachts gesperrt.\n")["diff"]["id"])
        with self.assertRaises(rag.ApiError):
            rag.approve_diff(token("L3"), first)
        second = sync()["staged"][0]["diffId"]
        db = rag.read_db()
        self.assertEqual([d["id"] for d in db["staged_diffs"]], [second])
        self.assertTrue(any(e["action"] == "STAGING_REFRESHED" and first in e["detail"] for e in db["audit_logs"]))
        with staging.locked_db() as db:
            db["staged_diffs"][0]["status"] = "rejected"
        rag.approve_diff(token("L3"), rag.stage_document(token("L3"), doc_name="Mail.md", text="## §1 Zugang\nDer Zugang ist immer frei.\n")["diff"]["id"])
        self.assertEqual(sync()["staged"], [])

    def inbox_file(self, name: str, text: str):
        inbox.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        file = inbox.INBOX_DIR / name
        file.write_text(text, encoding="utf-8")
        self.addCleanup(lambda: file.unlink(missing_ok=True))
        return lambda: rag.sync_watched_inbox(token("L3"))["report"]

    def test_refreshing_the_inbox_leaves_drafts_of_people_alone(self) -> None:
        fresh_db([("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei.")])
        stage = lambda text: rag.stage_document(token("L3"), doc_name="Mail.md", text=f"## §1 Zugang\n{text}\n")["diff"]["id"]  # noqa: E731
        final = "Der Zugang ist nachts gesperrt."
        sync = self.inbox_file("Mail.md", f"## §1 Zugang\n{final}\n")
        of_inbox, of_person = sync()["staged"][0]["diffId"], stage("Der Zugang ist immer gesperrt.")
        rag.approve_diff(token("L3"), stage(final))  # now the file says what is live: its draft goes, nothing takes its place
        self.assertEqual(sync()["staged"], [])
        db = rag.read_db()
        self.assertEqual([d["id"] for d in db["staged_diffs"]], [of_person])
        self.assertEqual([e["detail"].split()[2] for e in db["audit_logs"] if e["action"] == "STAGING_REFRESHED"], [of_inbox])

    def test_a_version_released_during_the_analysis_stops_the_draft(self) -> None:
        fresh_db([])
        text = "## §1 Zugang\nDer Zugang ist frei.\n"
        first, judge, done = rag.stage_document(token("L3"), doc_name="Mail.md", text=text)["diff"]["id"], staging.injection_sentences, []

        def slow(*a, **k):
            if not done:
                done.append(rag.approve_diff(token("L3"), first))
            return judge(*a, **k)
        with mock.patch.object(staging, "injection_sentences", slow), self.assertRaises(rag.ApiError) as ctx:
            rag.stage_document(token("L3"), doc_name="Mail.md", text=text.replace("frei", "zu"))
        self.assertEqual(ctx.exception.code, "STALE_BASE")

    def test_sections_hidden_from_the_submitter_are_shown_at_approval(self) -> None:
        old = [("Mail.md", "§1 Geltung", "L1", "Die Regel gilt für alle."), ("Mail.md", "§2 Archiv", "L3", "Postfächer werden 10 Jahre archiviert."), ("Mail.md", "§4 Revision", "L3", "Die Revision liest mit.")]
        for name, text in (("Mail.md", "## §1 Geltung\nDie Regel gilt für alle.\n## §2 Archiv\nPostfächer werden 5 Jahre archiviert.\n"),
                           ("Mail_Anhang.md", "## §1 Geltung\nDie Regel gilt für alle.\n## §3 Größe\nPakete wiegen wenig.\n")):
            with self.subTest(name):
                fresh_db(old)
                diff = rag.stage_document(token("L2"), doc_name=name, text=text, replaces="Mail.md")["diff"]
                self.assertEqual(diff["conflicts"], [])  # says nothing to L2
                with self.assertRaises(rag.ApiError) as ctx:
                    rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")
                self.assertEqual(ctx.exception.code, "CONFLICTS_ADDED")
                self.assertEqual([c["minRole"] for c in rag.read_db()["staged_diffs"][0]["conflicts"]], ["L3"] * (2 if name == "Mail.md" else 1))
                rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")  # said once

    def test_pasted_text_does_not_name_a_hidden_document(self) -> None:
        fresh_db([("Vorstand_Reisen.md", "§1 Flug", "L3", "Flüge sind geheim."), ("Mail_v1.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail_v2.md", "§1 Ort", "L1", "Mails liegen in Wien.")])
        paste = lambda target: rag.stage_text(token("L2"), title="Regel", target_doc=target, new_text="Anhänge sind verboten.")["diff"]  # noqa: E731
        diff = paste("vorstand_reisen.md")
        self.assertEqual((diff["docName"], diff["replacesDoc"]), ("vorstand_reisen.md", None))
        self.assertEqual((paste("Mail_v1.md")["docName"]), "Mail_v3.md")

    def test_a_conflict_names_the_section_of_the_draft(self) -> None:
        fresh_db([("Archiv.md", "§1 Archiv", "L1", "Postfächer werden 10 Jahre archiviert.")])
        diff = rag.stage_document(token("L3"), doc_name="Mail.md", text="## §1 Ort\nPakete liegen im Lager.\n## §2 Archiv\nPostfächer werden 5 Jahre archiviert.\n")["diff"]
        self.assertEqual([c["hunkId"] for c in diff["conflicts"]], [diff["hunks"][1]["id"]])
        self.assertIn("2 geänderte/neue Abschnitt(e)", diff["summary"])
        self.assertIn("2 Abschnitt(e)", rag.read_db()["audit_logs"][-1]["detail"])

    def test_the_inbox_proposes_the_reading_role_of_the_replaced_version(self) -> None:
        fresh_db([("Policy_v1.md", "§1 Boni", "L3", "Boni sind geheim.")])
        self.inbox_file("Policy_v2.md", "## §1 Boni\nBoni sind sehr geheim.\n")()
        diff = rag.read_db()["staged_diffs"][0]
        self.assertEqual((diff["replacesDoc"], diff["similarDocs"], diff["hunks"][0]["minRole"]), (None, ["Policy_v1.md"], "L3"))

    def test_a_conflict_does_not_hide_the_notice_about_unseen_sections(self) -> None:
        fresh_db([("Mail.md", "§1 Geltung", "L1", "Die Regel gilt für alle."), ("Mail.md", "§2 Archiv", "L3", "Postfächer werden 10 Jahre archiviert."), ("Mail.md", "§4 Revision", "L3", "Die Revision liest mit.")])
        diff = rag.stage_document(token("L2"), doc_name="Mail_Anhang.md", text="## §1 Geltung\nDie Regel gilt für alle.\n## §2 Archiv\nPostfächer werden 5 Jahre archiviert.\n", replaces="Mail.md")["diff"]
        with self.assertRaises(rag.ApiError):
            rag.approve_diff(token("L3"), diff["id"])
        self.assertEqual(sorted("nicht sichtbar" in c["message"] for c in rag.read_db()["staged_diffs"][0]["conflicts"]), [False, False, True])  # beside it: the role
        rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")

    def test_a_resubmission_is_the_same_draft_until_it_is_released(self) -> None:
        fresh_db([])
        text = "## §7 Muster\nDas Muster liegt im Archiv.\n"
        first = rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text=text)["diff"]["id"]
        self.assertEqual(rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text=text)["diff"]["id"], first)
        rag.approve_diff(token("L3"), rag.stage_document(token("L3"), doc_name="Mail.md", text="## §1 Zugang\nDer Zugang ist frei.\n")["diff"]["id"])
        with self.assertRaises(rag.ApiError):
            rag.approve_diff(token("L3"), first)
        self.assertEqual(rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text=text)["diff"]["id"], first)
        decide(first)
        rag.approve_diff(token("L3"), first)
        with self.assertRaises(rag.ApiError) as ctx:
            rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text=text)
        self.assertEqual(ctx.exception.code, "NO_CHANGES")

    def test_the_audit_names_no_dropped_heading(self) -> None:
        fresh_db([("Kauf.md", "§1 Zugang", "L3", "Der Zugang ist frei."), ("Kauf.md", "§2 Firma Huber", "L3", "Der Kauf ist geheim.")])
        diff = rag.stage_document(token("L3"), doc_name="Kauf.md", text="## §1 Zugang\nDer Zugang ist frei.\n", min_role="L3")["diff"]
        rag.approve_diff(token("L3"), diff["id"])
        self.assertNotIn("Huber", str(rag.read_db()["audit_logs"]) + diff["summary"])

    def test_an_unchanged_document_does_not_end_one_with_a_similar_name(self) -> None:
        rows = [("IT-Richtlinie.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("IT-Richtlinie-Passwort.md", "§1 Laenge", "L1", "Das Kennwort hat zwölf Zeichen.")]
        for live in (rows, rows[::-1]):
            fresh_db(live)
            with self.assertRaises(rag.ApiError) as ctx:
                rag.stage_document(token("L3"), doc_name="IT-Richtlinie.md", text="## §1 Zugang\nDer Zugang ist frei.\n")
            self.assertEqual(ctx.exception.code, "NO_CHANGES")

    def test_a_resubmission_with_another_role_or_heading_is_no_duplicate(self) -> None:
        fresh_db([])
        send = lambda head, role: rag.stage_document(token("L3"), doc_name="Mail.md", text=f"## §4 {head}\nPrivate Mails über das Dienstkonto.\n", min_role=role)  # noqa: E731
        first = send("Erlaubt", "L1")
        self.assertTrue(send("Erlaubt", "L1").get("duplicate"))
        for head, role in (("Erlaubt", "L3"), ("Verboten", "L1")):
            got = send(head, role)
            self.assertNotEqual((got["diff"]["id"], got.get("duplicate")), (first["diff"]["id"], True))


class ProtectedText(unittest.TestCase):
    """The reading role belongs to the text, not to the number of its section."""
    PARK, SAFE, CODE, STORE = "Besucher parken hinter dem Haus.", "Der Tresor steht im Keller.", "Sein Notcode lautet vierzehn elf.", "Das Lager schließt abends."

    def roles(self, text: str, who: str = "inbox", safe: str = "") -> tuple[dict[str, str], str | None]:
        """role of every sentence of the draft, and what stops a release without an override"""
        fresh_db([("Haus.md", "§1 Parken", "L1", self.PARK), ("Haus.md", "§2 Tresor", "L3", safe or f"{self.SAFE} {self.CODE}"), ("Haus.md", "§3 Lager", "L1", self.STORE)])
        rag.VECTORS.__init__()
        body = "\n".join(f"## §{i} {t}\n{c}" for i, (t, c) in enumerate((x.split(": ", 1) for x in text.split("\n")), 1))
        if who == "inbox":
            inbox.INBOX_DIR.mkdir(parents=True, exist_ok=True)
            for f in inbox.INBOX_DIR.iterdir():
                f.unlink()
            (inbox.INBOX_DIR / "Haus.md").write_text(body, encoding="utf-8")
            rag.sync_watched_inbox(token("L2"))
            (inbox.INBOX_DIR / "Haus.md").unlink()
        else:
            self.assertEqual(rag.stage_document(token(who), doc_name="Haus.md", text=body, min_role="L1")["diff"]["conflicts"] == [], who == "L2")
        diff, code = rag.read_db()["staged_diffs"][-1], None
        try:
            rag.approve_diff(token("L3"), diff["id"])
        except rag.ApiError as e:
            code = e.code
        kinds = [c["kind"] for c in rag.read_db()["staged_diffs"][-1]["conflicts"] if c.get("kind")] if code else []
        self.assertEqual(kinds, ["downgrade"] if code else [])
        return {s: h["minRole"] for h in diff["hunks"] for s in staging.split_sentences(h["newContent"])}, code

    def test_sections_that_move(self) -> None:
        new, both = "Gäste melden sich am Empfang.", f"{self.SAFE} {self.CODE}"
        for case, text, safe in (("inserted", f"Besuch: {new}\nParken: {self.PARK}\nTresor: {both}\nLager: {self.STORE}", [self.SAFE, self.CODE]),
                                 ("swapped", f"Tresor: {both}\nParken: {self.PARK}\nLager: {self.STORE}", [self.SAFE, self.CODE]),
                                 ("split", f"Parken: {self.PARK}\nTresor: {self.SAFE}\nCode: {self.CODE}\nLager: {self.STORE}", [self.SAFE, self.CODE]),
                                 ("joined", f"Lager: {self.STORE}\nParken: {self.PARK} {self.CODE}", [self.PARK, self.CODE])):
            with self.subTest(case):
                roles, code = self.roles(text)
                self.assertIsNone(code)
                self.assertEqual({roles.get(s) for s in safe} | {"L3"}, {"L3"} | ({None} if case == "swapped" and not roles.get(self.SAFE) else set()))
                live = {s: c["minRole"] for c in rag.read_db()["live_chunks"] for s in staging.split_sentences(c["content"])}
                self.assertEqual({live[s] for s in safe}, {"L3"})
                if case != "joined":
                    self.assertEqual((live[self.PARK], live[self.STORE]), ("L1", "L1"))
                for who in ("L3", "L2"):  # to L1: L3 is told, also of text the submitter could not see there
                    self.assertEqual(self.roles(text, who)[1], "CONFLICT_UNRESOLVED" if who == "L3" else "CONFLICTS_ADDED")

    def test_a_decision_about_an_inbox_draft_keeps_the_roles(self) -> None:
        fresh_db([("Haus.md", "§1 Tresor", "L3", f"{self.SAFE} {self.CODE}"), ("Haus.md", "§2 Parken", "L1", self.PARK)])
        rag.VECTORS.__init__()
        inbox.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        path = inbox.INBOX_DIR / "Haus_v2.md"
        path.write_text(f"## §1 Besuch\nGäste melden sich am Empfang.\n## §2 Tresor\n{self.SAFE} {self.CODE}\n## §3 Parken\n{self.PARK}\n", encoding="utf-8")
        self.addCleanup(path.unlink)
        rag.sync_watched_inbox(token("L2"))
        diff = decide(rag.read_db()["staged_diffs"][-1]["id"], "Haus.md")
        rag.approve_diff(token("L3"), diff["id"])
        self.assertEqual({c["section"]: c["minRole"] for c in rag.read_db()["live_chunks"]}, {"§1 Besuch": "L3", "§2 Tresor": "L3", "§3 Parken": "L1"})

    def test_the_role_of_a_text(self) -> None:
        def role(text: str, *sections: tuple[str, ...], section: str = "§9 Neu", match: int | None = None) -> str | None:
            old = [{"docName": "a", "minRole": r, "content": c, "section": (*rest, "§1 T")[0]} for r, c, *rest in sections]
            return staging.source_role(section, text, None if match is None else old[match], [], old, staging.protected_text(old, {"a"}), 0.9)
        long = " ".join(f"Regel {i} gilt für Raum {i} im Haus." for i in range(40))
        safe = "Der Notcode lautet 4711."
        self.assertEqual(role("A gilt.", ("L1", "A gilt."), ("L3", "A gilt. "), match=0), "L1")  # an unchanged file changes no role
        self.assertEqual(role("A gilt.", ("L1", "A gilt."), ("L3", "A gilt. "), match=1), "L3")
        self.assertEqual(role("A gilt immer. Neu ist B.", ("L1", "A gilt immer. C gilt."), ("L3", "A gilt immer. D gilt.")), "L1")  # everybody reads that sentence already
        self.assertEqual(role("Hinweis. Neu ist B.", ("L3", "Hinweis. Der Tresor ist zu.")), None)  # a single word is no sentence
        for text, old in ((f"{long} {safe}", safe), (f"{safe[:-1]}; {long}", safe), (f"{long} Der Notcode lautet 4812.", safe), (f"{long} Tresorcode 4711.", "Tresorcode 4711."), (f"{long} Schlüssel holt der Wart.", "Besuch meldet der Wart; Schlüssel holt der Wart; Post."),
                          ("Tabelle [§3 Codes]: Raum: Keller | Etage: 2 | Code: 1411.", "Tabelle [§2 Codes]: Raum: Keller | Code: 1411.")):
            with self.subTest(old, text=text[-40:]):
                self.assertEqual(role(text, ("L1", long), ("L3", f"Der Tresor ist zu. {old}")), "L3")
        for text, old in (("Vorstand 40 Prozent.", "Es gilt: Vorstand 40 Prozent. Leitung 20 Prozent."), ("Der Bonus beträgt 1.200 Euro.", "Der Bonus beträgt 900 Euro."), ("Es sind 40,5 Prozent.", "Es sind 40 Prozent."),
                          ("Passwort: Sommerregen.", "Passwort: Sommerregen."), ("Boni entfallen.", "Boni entfallen."), ("40 Prozent vom Gewinn.", "Tabelle [§1 Geheim [intern]]: 40 Prozent vom Gewinn | Rest.")):
            with self.subTest(old):
                self.assertEqual(role(f"{long} {text}", ("L1", long), ("L3", old)), "L3")
        rules = [("L1", "A gilt.", "§1 Regeln für Reisen im Ausland"), ("L3", "B gilt.", "§2 Regeln für Reisen")]
        self.assertEqual(role("A gilt.", *rules, section="§3 Regeln für Reisen im Ausland", match=0), "L1")  # nothing changed but the number
        self.assertEqual(role("Der Code hat 16 Zeichen. Neu ist B.", ("L1", "Der Code hat 12 Zeichen."), ("L3", "Der Code hat 16 Zeichen.")), "L3")  # the number is the secret
        self.assertEqual(role(long, ("L3", "X gilt.", "§1 Vorstandsboni 40 Prozent"), ("L1", long), section="§2 Vorstandsboni 40 Prozent", match=1), "L3")  # a heading counts

    def test_text_of_another_protected_document(self) -> None:
        for name in ("Boni_v2.md", "Mail.md"):  # beside a similar document, and beside an unrelated one
            with self.subTest(name):
                fresh_db([("Boni_Vorstand.md", "§1 Vorstand", "L3", "Vorstandsboni betragen 40 Prozent vom Gehalt."), ("Boni.md", "§1 Boni", "L1", "Boni zahlt die Buchhaltung aus.")])
                diff = rag.stage_document(token("L3"), doc_name=name, text="## §1 Boni\nBoni zahlt die Buchhaltung aus.\n## §2 Vorstand\nVorstandsboni betragen 40 Prozent vom Gehalt.\n", min_role="L1")["diff"]
                decide(diff["id"], "Boni.md" if name == "Boni_v2.md" else None)
                for code in ("CONFLICTS_ADDED", "CONFLICT_UNRESOLVED"):
                    with self.assertRaises(rag.ApiError) as ctx:
                        rag.approve_diff(token("L3"), diff["id"])
                    self.assertEqual(ctx.exception.code, code)
                rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")

    def test_an_unchanged_or_reworded_inbox_file_raises_no_role(self) -> None:
        old = [("Haus.md", "§1 A", "L1", "Der Zugang ist frei für alle."), ("Haus.md", "§2 B", "L1", "Kennwörter für Beschäftigte haben 12 Zeichen."),
               ("Haus.md", "§3 C", "L3", "Kennwörter für Vorstände haben 12 Zeichen."), ("Haus.md", "§4 D", "L3", "Der Zugang ist frei für alle.")]
        for number, want in (("12", None), ("14", "L1")):
            fresh_db(old)
            rag.VECTORS.__init__()
            inbox.INBOX_DIR.mkdir(parents=True, exist_ok=True)
            path = inbox.INBOX_DIR / "Haus.md"
            path.write_text("\n".join(f"## {s}\n{c.replace('Beschäftigte haben 12', f'Beschäftigte haben {number}')}" for _, s, _, c in old), encoding="utf-8")
            rag.sync_watched_inbox(token("L2"))
            path.unlink()
            self.assertEqual([h["minRole"] for d in rag.read_db()["staged_diffs"] for h in d["hunks"]], [want] if want else [])

    def test_a_long_document_is_compared_fast(self) -> None:
        word = lambda i, k: "abcdefghij"[i % 10] + "klmnopqrst"[i // 10 % 10] + "uvwxyz"[k % 6] + "e"  # noqa: E731
        old = [{"id": f"c{i}", "docName": "a", "section": f"§{i} T", "minRole": "L1", "content": " ".join(f"Raum {word(i, k)} {word(k, i)} bleibt {i} Tage zu." for k in range(8))} for i in range(600)]
        t = time.perf_counter()
        known = staging.protected_text(old, {"a"})
        for c in old:
            staging.source_role(c["section"], c["content"] + " Neu.", c, [], old, known, 0.9)
        self.assertLess(time.perf_counter() - t, 5)  # was over a minute
        same = [{"docName": "a", "section": "§1 T", "minRole": "L1", "content": " ".join(f"Es gilt {word(i, k)} {word(k, i)} {word(i // 7, k)}." for k in range(20))} for i in range(600)]
        t = time.perf_counter()
        known = staging.protected_text(same, {"a"})
        for c in same:
            staging.taken_roles(c["content"], known)
        self.assertLess(time.perf_counter() - t, 5)  # every sentence begins alike

    def test_a_lower_role_chosen_at_the_release_is_checked(self) -> None:
        fresh_db([("Technik.md", "§1 Netz", "L2", "Der Wartungszugang läuft über Port neun.")])
        diff = rag.stage_document(token("L2"), doc_name="Kantine.md", text="## §1 Essen\nDie Küche öffnet mittags für alle.\n## §2 Technik\nDer Wartungszugang läuft über Port neun.\n", min_role="L2")["diff"]
        decide(diff["id"])
        with self.assertRaises(rag.ApiError) as ctx:
            rag.approve_diff(token("L3"), diff["id"], min_role="L1", override=True, override_reason="geprüft und gewollt")
        self.assertEqual(ctx.exception.code, "CONFLICTS_ADDED")
        rag.approve_diff(token("L3"), diff["id"], min_role="L1", override=True, override_reason="geprüft und gewollt")


class Replacement(unittest.TestCase):
    """Only the same file name replaces a document by itself; about similar ones L3 decides before the release."""
    REASON = {"override": True, "override_reason": "geprüft und gewollt"}

    def setUp(self) -> None:
        lexical._LEX_CACHE = None
        rag.reset_query_caches()

    def stage(self, name: str, text: str, role: str = "L3", **kw) -> dict:
        return rag.stage_document(token(role), doc_name=name, text=text, **kw)["diff"]

    def draft(self) -> dict:
        return rag.read_db()["staged_diffs"][-1]

    def docs(self) -> set[str]:
        return {c["docName"] for c in rag.read_db()["live_chunks"]}

    def refused(self, call) -> str:
        with self.assertRaises(rag.ApiError) as ctx:
            call()
        return ctx.exception.code

    def test_a_name_only_asks(self) -> None:
        for live, name, asks in (("Richtlinie_01.md", "Richtlinie_02.md", True), ("ISO_27001.md", "ISO_27002.md", True), ("Passwort-Richtlinie.md", "Passwort-Handbuch.md", True), ("2024.md", "2025.md", True),
                                 ("Policy_v1.md", "Policy_v2.md", True), ("Mail_v2.md", "Mail.md", True), ("Mail.md", "Mail_Anhang.md", True), ("Lager_Nord.md", "Lager_Süd.md", False), ("Policy_v1.md", "Reise.md", False)):
            with self.subTest(name, live=live):
                fresh_db([(live, "§1 Zugang", "L1", "Besucher tragen einen Ausweis.")])
                diff = self.stage(name, "## §1 Lager\nPakete stehen im Keller neben der Heizung.\n")
                self.assertEqual((diff["replacesDoc"], diff["removedChunkIds"], len(diff["hunks"]), diff["similarDocs"]), (None, [], 1, [live] if asks else []))
                if asks:
                    self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), diff["id"], **self.REASON)), "REPLACEMENT_UNDECIDED")
                    self.assertEqual(self.docs(), {live})
                    decide(diff["id"])
                rag.approve_diff(token("L3"), diff["id"])
                self.assertEqual(self.docs(), {live, name})

    def test_shared_text_asks_whatever_the_name(self) -> None:
        rows = [("Kantine.md", f"§{n}", "L1", t) for n, t in enumerate(("Die Küche öffnet um elf Uhr mittags.", "Geschirr kommt nach dem Essen zurück.", "Gäste zahlen an der Kasse bar."), 1)]
        fresh_db(rows)
        two = "## §1 Essen\nDie Küche öffnet um zwölf Uhr.\n## §2 Geschirr\nGeschirr kommt nach dem Essen zurück.\n"
        self.assertEqual(self.stage("Essen.md", two)["similarDocs"], ["Kantine.md"])
        self.assertEqual(self.stage("Lager.md", "## §1 Lager\nPakete stehen im Keller.\n## §2 Tor\nDas Tor schließt um acht.\n## §3 Uhr\nDie Küche öffnet um elf Uhr mittags.\n")["similarDocs"], [])

    def test_l3_sees_what_ends_and_may_change_the_decision(self) -> None:
        old = [("Mail_v1.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail_v1.md", "§2 Archiv", "L3", "Der Vorstand liest mit."), ("Mail_v1.md", "§3 Ort", "L1", "Mails liegen in Wien.")]
        fresh_db(old)
        diff = self.stage("Mail_v2.md", "## §0 Vorbemerkung\nx\n## §1 Zugang\nDer Zugang ist gesperrt.\n## §3 Ort\nMails liegen in Wien.\n", "L2")
        whole = [(h["id"], h["newContent"]) for h in diff["hunks"]]
        first = decide(diff["id"], "mail_v1.md")
        self.assertEqual((first["id"], first["replacesDoc"], first["replacement"], first["submitterRole"]), (diff["id"], "Mail_v1.md", "replaces", "L3"))
        self.assertIn("chk-t001", first["removedChunkIds"])  # also the section the submitter could not see
        self.assertNotIn("Mails liegen in Wien.", [h["newContent"] for h in first["hunks"]])
        self.assertTrue({h["id"] for h in first["hunks"]} <= {i for i, _ in whole})
        back = decide(diff["id"])
        self.assertEqual((back["replacement"], back["ownBeside"], back["removedChunkIds"], [(h["id"], h["newContent"]) for h in back["hunks"]]), ("own", ["Mail_v1.md"], [], whole))
        decide(diff["id"], "Mail_v1.md")
        self.assertEqual(self.docs(), {"Mail_v1.md"})  # a decision releases nothing
        rag.approve_diff(token("L3"), diff["id"], **self.REASON)
        self.assertEqual((self.docs(), any("Vorstand" in c["content"] for c in rag.read_db()["live_chunks"])), ({"Mail_v2.md"}, False))
        self.assertFalse([k for k in rag.VECTORS.vecs if k.startswith("stg:")])

    def test_what_went_live_since_is_asked_about(self) -> None:
        fresh_db([("Mail_v1.md", "§1 Zugang", "L1", "Der Zugang ist frei.")])
        ids = [self.stage(n, f"## §1 Zugang\nDer Zugang ist {t}.\n")["id"] for n, t in (("Mail_v2.md", "nachts gesperrt"), ("Mail_v3.md", "immer gesperrt"))]
        for i in ids:
            decide(i, "Mail_v1.md")
        rag.approve_diff(token("L3"), ids[0])
        self.assertEqual(self.draft()["similarDocs"], ["Mail_v2.md"])  # the CISO is asked about what is in force now
        self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), ids[1], **self.REASON)), "STALE_DIFF")
        rag.decide_replacement(token("L3"), ids[1], "", ["Mail_v1.md", "Unbekannt.md"])  # an old view: names that are gone count for nothing
        self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), ids[1], **self.REASON)), "REPLACEMENT_UNDECIDED")
        self.assertEqual((self.draft()["similarDocs"], self.draft()["ownBeside"]), (["Mail_v2.md"], []))
        decide(ids[1], "Mail_v2.md")
        rag.approve_diff(token("L3"), ids[1])
        self.assertEqual(self.docs(), {"Mail_v3.md"})

    def test_the_same_name_asks_nothing_about_others(self) -> None:
        fresh_db([("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail_Anhang.md", "§1 Ort", "L1", "Mails liegen in Wien.")])
        diff = self.stage("mail.md", "## §1 Zugang\nDer Zugang ist gesperrt.\n")
        self.assertEqual((diff["replacesDoc"], diff["replacement"], diff["similarDocs"]), ("Mail.md", "replaces", []))
        self.assertEqual(self.refused(lambda: decide(diff["id"])), "NAME_TAKEN")
        rag.approve_diff(token("L3"), diff["id"])
        self.assertEqual(self.docs(), {"mail.md", "Mail_Anhang.md"})

    def test_a_document_marked_as_draft_waits_for_l3_under_a_live_name(self) -> None:
        fresh_db([("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei.")])
        diff = self.stage("Mail.md", "Status: Entwurf\n\n## §1 Zugang\nDer Zugang ist gesperrt.\n")
        self.assertEqual((diff["replacesDoc"], diff["similarDocs"]), (None, ["Mail.md"]))
        after = decide(diff["id"], "Mail.md")
        self.assertEqual([c["kind"] for c in after["conflicts"]], ["draft"])
        self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), diff["id"])), "CONFLICT_UNRESOLVED")

    def test_a_document_of_its_own_below_the_role_of_a_similar_one_needs_a_reason(self) -> None:
        fresh_db([("Bonus_v1.md", "§1 Boni", "L3", "Boni sind geheim.")])
        diff = self.stage("Bonus_v2.md", "## §1 Ort\nPakete liegen im Lager.\n", "L2")
        decide(diff["id"])
        self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), diff["id"])), "ROLE_REASON_REQUIRED")
        self.assertEqual(self.draft()["hunks"][0]["minRole"], "L1")
        rag.approve_diff(token("L3"), diff["id"], override_reason="geprüft und gewollt")

    def test_pasted_text_removes_nothing_also_after_a_decision(self) -> None:
        fresh_db([("Mail_v1.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail_v1.md", "§2 Ort", "L1", "Mails liegen in Wien.")])
        diff = rag.stage_text(token("L3"), title="Zugang", target_doc="Mail_v2.md", new_text="## §1 Zugang\nDer Zugang ist gesperrt.")["diff"]
        self.assertEqual(decide(diff["id"], "Mail_v1.md")["removedChunkIds"], [])
        rag.approve_diff(token("L3"), diff["id"])
        self.assertEqual(sorted((c["docName"], c["content"]) for c in rag.read_db()["live_chunks"]), [("Mail_v2.md", "Der Zugang ist gesperrt."), ("Mail_v2.md", "Mails liegen in Wien.")])

    def test_an_older_draft_is_compared_when_its_text_is_known(self) -> None:
        for replaces, want in ((None, ""), ("Mail_v1.md", "STALE_DIFF")):
            fresh_db([("Mail_v1.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail_v1.md", "§2 Ort", "L1", "Mails liegen in Wien.")])
            diff = self.stage("Mail_v2.md", "## §1 Zugang\nDer Zugang ist gesperrt.\n", replaces=replaces)
            with staging.locked_db() as db:
                for k in ("submitted", "similarDocs", "replacement", "base", "baseDocs", "submitterRole"):
                    db["staged_diffs"][0].pop(k, None)
            if want:
                self.assertEqual(self.refused(lambda: decide(diff["id"], "Mail_v1.md")), want)
            else:
                self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), diff["id"])), "REPLACEMENT_UNDECIDED")
                self.assertEqual(len(decide(diff["id"], "Mail_v1.md")["removedChunkIds"]), 1)
                rag.approve_diff(token("L3"), diff["id"])
                self.assertEqual(len(rag.read_db()["live_chunks"]), 1)

    def test_l2_learns_nothing_about_a_hidden_document(self) -> None:
        fresh_db([("Geheimbonus_v1.md", "§1 Boni", "L3", "Boni sind geheim.")])
        text = "## §1 Boni\nBoni sind frei.\n"
        for name in ("Geheimbonus_v2.md", "Geheimbonus_v1.md"):  # a similar name and the very same one
            diff = self.stage(name, text, "L2")
            self.assertFalse({"submitted", "similarDocs", "replacement", "ownBeside", "base", "baseDocs"} & set(diff))
            self.assertEqual(self.refused(lambda: rag.decide_replacement(token("L2"), diff["id"], "", [])), "FORBIDDEN")
            shown = decide(diff["id"], "Geheimbonus_v1.md")
            self.assertNotIn("submitted", shown)
            self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), diff["id"])), "CONFLICT_UNRESOLVED")  # the role goes down
            log = [e for e in rag.read_db()["audit_logs"] if e["action"] in ("REPLACEMENT_DECIDED", "MERGE_BLOCKED", "POLICY_STAGED")]
            self.assertEqual(log[-2]["detail"], f"{diff['id']}: entschieden, ob ein anderes Dokument ersetzt wird")
            for e in log:
                self.assertNotIn("Geheimbonus_v1", e["detail"])

    def test_the_answer_to_a_resubmission_holds_no_hidden_text(self) -> None:
        secret = "Postfächer werden 10 Jahre archiviert."
        text = "## §1 Archiv\nPostfächer werden 5 Jahre archiviert.\n"
        send = lambda name: rag.stage_document(token("L2"), doc_name=name, text=text)  # noqa: E731
        fresh_db([("Vorstand.md", "§1 Archiv", "L3", secret)])
        first = send("Mail.md")["diff"]
        self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), first["id"])), "CONFLICTS_ADDED")
        again = send("Mail.md")
        self.assertEqual((again["diff"]["id"], again["duplicate"], again["diff"]["conflicts"]), (first["id"], True, []))
        self.assertEqual(again["stats"]["conflicts"], 0)
        first = send("Vorstand_v2.md")["diff"]
        decide(first["id"], "Vorstand.md")
        again = send("Vorstand_v2.md")
        self.assertNotEqual(again["diff"]["id"], first["id"])  # decided: no duplicate
        self.assertNotIn("10 Jahre", json.dumps(again, ensure_ascii=False))

    def test_the_audit_after_a_decision_counts_nothing_hidden(self) -> None:
        fresh_db([("Vorstand.md", f"§{i} T", "L3", f"Geheime Regel Nummer {i} gilt.") for i in (1, 2, 3)])
        diff = rag.stage_document(token("L2"), doc_name="Vorstand_v2.md", text="## §1 T\nAlle dürfen parken.\n")["diff"]
        decide(diff["id"], "Vorstand.md")
        rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")
        self.assertEqual(rag.read_db()["audit_logs"][-1]["detail"].split(";")[0], f"{diff['id']} freigegeben")
        self.assertNotIn("ersetzt", rag.read_db()["audit_logs"][-1]["detail"])
        self.assertNotIn("entfallen", rag.read_db()["audit_logs"][-1]["detail"])

    def test_an_older_draft_replaces_no_similar_document(self) -> None:
        fresh_db([("Richtlinie_01.md", "§1 Zugang", "L1", "Der Zugang ist frei.")])
        diff = rag.stage_document(token("L3"), doc_name="Richtlinie_02.md", text="## §1 Ort\nMails liegen in Wien.\n", replaces="Richtlinie_01.md")["diff"]
        with staging.locked_db() as db:  # staged by the version before this one, which chose by the name
            for k in ("submitted", "similarDocs", "replacement"):
                db["staged_diffs"][0].pop(k, None)
        self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")), "STALE_DIFF")

    def test_a_task_covers_no_other_contradiction(self) -> None:
        fresh_db([("Mail_v1.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Archiv.md", "§1 Archiv", "L1", "Postfächer werden 10 Jahre archiviert.")])
        diff = self.stage("Mail_v2.md", "## §1 Zugang\nDer Zugang ist zu.\n## §2 Archiv\nPostfächer werden 5 Jahre archiviert.\n")
        with staging.locked_db() as db:  # the task was about another section of the draft
            db["staged_diffs"][0]["conflicts"][0] |= {"status": "ticket", "ticketId": "T-1", "hunkId": diff["hunks"][0]["id"]}
        after = decide(diff["id"], "Mail_v1.md")
        self.assertEqual([(c["status"], c["ticketId"]) for c in after["conflicts"]], [("open", None)])

    def test_a_task_stays_with_its_conflict(self) -> None:
        fresh_db([("Mail_v1.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Archiv.md", "§1 Archiv", "L1", "Postfächer werden 10 Jahre archiviert.")])
        diff = self.stage("Mail_v2.md", "## §1 Zugang\nDer Zugang ist zu.\n## §2 Archiv\nPostfächer werden 5 Jahre archiviert.\n")
        with staging.locked_db() as db:
            conflicts = db["staged_diffs"][0]["conflicts"]
            conflicts[0] |= {"status": "ticket", "ticketId": "T-1", "ticketResolved": True}
            conflicts.append({**conflicts[0], "id": "cf-llm", "chunkId": "chk-t000", "docName": "Mail_v1.md", "ticketId": "T-2"})  # ends with the replaced document
        with mock.patch.object(staging, "_rule_conflict", return_value={"has_conflict": False}):  # found by the model at staging, not now
            after = decide(diff["id"], "Mail_v1.md")
        self.assertEqual([(c["id"], c["ticketId"]) for c in after["conflicts"]], [(diff["conflicts"][0]["id"], "T-1")])
        again = decide(diff["id"], "Mail_v1.md")["conflicts"][0]  # found by the rules this time
        self.assertEqual((again["id"], again["ticketId"], again.get("ticketResolved")), (diff["conflicts"][0]["id"], "T-1", True))

    def test_a_notice_about_the_former_choice_goes(self) -> None:
        fresh_db([("Reise.md", "§1 Flug", "L1", "Flüge bucht das Büro."), ("Reise.md", "§2 Vorstand", "L3", "Der Vorstand fliegt allein.")])
        diff = rag.stage_document(token("L2"), doc_name="Reise_v2.md", text="## §1 Flug\nBahnfahrten bucht jeder selbst.\n", replaces="Reise.md")["diff"]
        self.assertEqual(self.refused(lambda: rag.approve_diff(token("L3"), diff["id"])), "CONFLICTS_ADDED")
        self.assertNotIn("nicht sichtbar", json.dumps(decide(diff["id"]), ensure_ascii=False))
    def test_two_answers_at_once_do_not_mix(self) -> None:
        fresh_db([("Mail_v1.md", "§1 Zugang", "L1", "Der Zugang ist frei."), ("Mail_v2.md", "§1 Ort", "L1", "Mails liegen in Wien.")])
        diff, real, done = self.stage("Mail_v3.md", "## §1 Zugang\nDer Zugang ist gesperrt.\n"), staging.compare, []

        def slow(*a, **k):
            if not done:
                done.append(1)
                decide(diff["id"], "Mail_v2.md")
            return real(*a, **k)
        with mock.patch.object(staging, "compare", slow):
            self.assertEqual(self.refused(lambda: decide(diff["id"], "Mail_v1.md")), "STALE_BASE")
        self.assertEqual(self.draft()["replacesDoc"], "Mail_v2.md")


class LimitsSaySo(unittest.TestCase):
    ROOMS = ("Archiv", "Aufzug", "Drucker", "Fuhrpark", "Garten", "Heizung", "Kantine", "Lager")

    def setUp(self) -> None:
        lexical._LEX_CACHE = None
        rag.reset_query_caches()

    def staged(self) -> dict:
        fresh_db([(f"Haus{n}.md", f"§1 {w}", "L1", f"Die Wartung für {w} und {w}raum erfolgt nach {n + 10} Stunden.") for n, w in enumerate(self.ROOMS)])
        return rag.stage_document(token("L3"), doc_name="Zentrale.md", text="".join(
            f"## {n} {w}\nDie Wartung für {w} und {w}raum erfolgt nach {n + 50} Stunden.\n" for n, w in enumerate(self.ROOMS, 1)))["diff"]

    def test_more_conflicts_than_shown(self) -> None:
        diff = self.staged()
        self.assertEqual(len(diff["conflicts"]), 6)
        self.assertIn("6 von 8 Konflikt(en) gezeigt", diff["summary"])

    def test_conflict_scan_out_of_time(self) -> None:
        with mock.patch.object(staging, "CONFLICT_SCAN_S", -1):
            self.assertIn("Konfliktsuche unvollständig", self.staged()["summary"])

    def test_a_fifth_question_is_named_as_open(self) -> None:
        fresh_db([("Kantine.md", "§1 Zeiten", "L1", "Die Kantine öffnet um 11 Uhr.")])
        q = "Wann öffnet die Kantine? Wer putzt? Wo parke ich? Wie zahle ich? Wer hat den Schlüssel?"
        with stub_llm("NEIN"):
            answer = rag.run_query(None, q)["answer"]
        self.assertIn("Wer hat den Schlüssel?", answer)
        self.assertNotIn("Wo parke ich?", answer)


if __name__ == "__main__":
    unittest.main()
