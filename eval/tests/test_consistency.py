"""One rule for one thing from import to answer: dates, table rows, durations, section numbers, limits that say so (invented texts)."""
from __future__ import annotations

import json
import subprocess
import unittest
from unittest import mock

from helpers import fresh_db, rag, split_sentences, stub_llm, token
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
        with self.assertRaises(rag.ApiError) as ctx:
            rag.stage_document(token("L3"), doc_name="Mail_Auszug.md", text=text)
        self.assertEqual(ctx.exception.code, "NO_CHANGES")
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

    def test_the_base_is_the_same_in_both_engines(self) -> None:
        live = [{"id": "chk-b2", "docName": "Prüf „Ä“.md", "section": "§2 Größe", "minRole": "L3", "content": "Zeile 1\nZeile \"2\"\t\\ Ende\u2028\u0001\u007f \ud800 😀"},
                {"id": "chk-a1", "docName": "Prüf „Ä“.md", "section": "§1 Übung", "minRole": "L1", "content": "Schlüssel übergeben."},
                {"id": "chk-c3", "docName": "Anderes.md", "section": "§1", "minRole": "L1", "content": "x"}]
        node = """const live=JSON.parse(require("fs").readFileSync(0,"utf8"));
            const rows=live.filter(c=>c.docName===live[0].docName).sort((x,y)=>x.id<y.id?-1:1).map(c=>[c.id,c.docName,c.section,c.minRole,c.content]);
            process.stdout.write(require("crypto").createHash("sha256").update(JSON.stringify(rows)).digest("hex"))"""
        out = subprocess.run(["node", "-e", node], input=json.dumps(live), capture_output=True, text=True, check=True).stdout
        self.assertEqual(staging._base(live, ["Prüf „Ä“.md"]), out)
        self.assertEqual(out, "88b0d5c9a9ab70b28a98c636ec1ee07d30cd8e6b34d08b5afd6f603d04557d19")
        self.assertEqual(staging._base(live, []), rag.sha256("[]"))

    def test_which_document_a_file_replaces(self) -> None:
        old = [("Mail.md", f"§{n} Regel", "L1", t) for n, t in enumerate(("Der Zugang ist frei.", "Weitergabe ist erlaubt.", "Mails bleiben 3 Tage."), 1)]
        same, other = "".join(f"## §{n} Regel\n{t}\n" for n, (*_, t) in enumerate(old[:2], 1)), "## §9 Lager\nPaletten stehen in Halle vier.\n"
        for name, text, want in (("mail.md", other, ["Mail.md"]), ("Mail_v2.md", other, ["Mail.md"]), ("Mail_Anhang.md", same + other, ["Mail.md"]),
                                 ("Mail_Anhang.md", "## §1 Regel\nDer Zugang ist frei.\n" + other, []), ("Lager.md", other, [])):
            fresh_db(old)
            diff = rag.stage_document(token("L3"), doc_name=name, text=text)["diff"]
            self.assertEqual((diff["baseDocs"], diff["replacesDoc"]), (want, want[0] if want else None), name)
            rag.approve_diff(token("L3"), diff["id"])
            self.assertEqual({c["docName"] for c in rag.read_db()["live_chunks"]}, {name} | ({"Mail.md"} if not want else set()))

    def test_a_hidden_document_of_that_name_is_reported_at_approval_only(self) -> None:
        fresh_db([("Kauf.md", "§1 Preis", "L3", "Der Preis ist geheim.")])
        diff = rag.stage_document(token("L2"), doc_name="Kauf.md", text="## §1 Lager\nPaletten stehen in Halle vier.\n")["diff"]
        self.assertEqual(diff["baseDocs"], [])
        with self.assertRaises(rag.ApiError) as ctx:
            rag.approve_diff(token("L3"), diff["id"])
        self.assertEqual(ctx.exception.code, "NAME_TAKEN")
        last = rag.read_db()["audit_logs"][-1]
        self.assertEqual((last["action"], last["detail"]), ("MERGE_BLOCKED", "Staging-Basis ist nicht mehr aktuell"))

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

    def test_the_same_name_comes_before_a_newer_version(self) -> None:
        fresh_db([])
        for name in ("Mail.md", "Mail_v2.md"):
            with staging.locked_db() as db:
                db["live_chunks"].append({"id": f"chk-{name}", "docName": name, "section": "§1 Zugang", "minRole": "L1", "content": f"Der Zugang zu {name} ist frei.",
                                          "updatedAt": f"2026-01-0{1 + len(db['live_chunks'])}T00:00:00.000Z", "sha256": "0" * 64, "approvedBy": "x"})
        base = lambda name: rag.stage_document(token("L3"), doc_name=name, text="## §1 Zugang\nDer Zugang ist gesperrt.\n")["diff"]["baseDocs"]  # noqa: E731
        self.assertEqual((base("Mail.md"), base("mail.md"), base("Mail_v3.md")), (["Mail.md"], ["Mail.md"], ["Mail_v2.md"]))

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

    def test_a_file_under_the_name_of_another_document_fails_once(self) -> None:
        text = "Status: Entwurf\n\n## §1 Zugang\nDer Zugang ist gesperrt.\n"
        fresh_db([])
        sync = self.inbox_file("Mail.md", text)
        sync()
        rag.approve_diff(token("L3"), rag.stage_document(token("L3"), doc_name="Mail.md", text="## §1 Zugang\nDer Zugang ist frei.\n")["diff"]["id"], override=True, override_reason="geprüft und gewollt")
        with mock.patch.object(inbox, "parse_upload", wraps=inbox.parse_upload) as read:
            self.assertEqual([len(sync()["failed"]) for _ in range(3)], [1, 1, 1])
        db = rag.read_db()
        self.assertEqual((read.call_count, db["staged_diffs"], [e["action"] for e in db["audit_logs"]].count("INBOX_FAILED")), (1, [], 1))

    def test_a_version_released_during_the_analysis_stops_the_draft(self) -> None:
        fresh_db([])
        text = "## §1 Zugang\nDer Zugang ist frei.\n"
        first, judge, done = rag.stage_document(token("L3"), doc_name="Mail_v2.md", text=text)["diff"]["id"], staging.injection_sentences, []

        def slow(*a, **k):
            if not done:
                done.append(rag.approve_diff(token("L3"), first))
            return judge(*a, **k)
        with mock.patch.object(staging, "injection_sentences", slow), self.assertRaises(rag.ApiError) as ctx:
            rag.stage_document(token("L3"), doc_name="Mail_v3.md", text=text)
        self.assertEqual(ctx.exception.code, "STALE_BASE")

    def test_sections_hidden_from_the_submitter_are_shown_at_approval(self) -> None:
        old = [("Mail.md", "§1 Geltung", "L1", "Die Regel gilt für alle."), ("Mail.md", "§2 Archiv", "L3", "Postfächer werden 10 Jahre archiviert."), ("Mail.md", "§4 Revision", "L3", "Die Revision liest mit.")]
        for name, text in (("Mail.md", "## §1 Geltung\nDie Regel gilt für alle.\n## §2 Archiv\nPostfächer werden 5 Jahre archiviert.\n"),
                           ("Mail_Anhang.md", "## §1 Geltung\nDie Regel gilt für alle.\n## §3 Größe\nPakete wiegen wenig.\n")):
            with self.subTest(name):
                fresh_db(old)
                diff = rag.stage_document(token("L2"), doc_name=name, text=text)["diff"]
                self.assertEqual(diff["conflicts"], [])  # says nothing to L2
                with self.assertRaises(rag.ApiError) as ctx:
                    rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")
                self.assertEqual(ctx.exception.code, "CONFLICTS_ADDED")
                self.assertEqual([c["minRole"] for c in rag.read_db()["staged_diffs"][0]["conflicts"]], ["L3"])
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

    def test_an_older_version_replaces_a_newer_one_only_with_a_reason(self) -> None:
        text = "## §1 Zugang\nDer Zugang ist {}.\n"
        for live, name, older in (("Mail_v2.md", "Mail_v1.md", True), ("Mail_v2.md", "Mail.md", True), ("Mail_v10.md", "Mail_v9.md", True), ("Mail_1.10.md", "Mail_1.9.md", True),
                                  ("Mail_01.03.2026.md", "Mail_15.02.2026.md", True), ("Mail_15.02.2026.md", "Mail_01.03.2026.md", False), ("Mail_12-2025.md", "Mail_01-2026.md", False), ("Mail_01-2026.md", "Mail_12-2025.md", True), ("Mail_v1.md", "Mail_v2.md", False), ("Mail.md", "Mail_2026.md", False),
                                  ("Mail_v2.md", "Mail_v2.md", False)):
            with self.subTest(name, live=live):
                fresh_db([(live, "§1 Zugang", "L1", "Der Zugang ist frei.")])
                self.inbox_file(name, text.format("gesperrt"))()
                (inbox.INBOX_DIR / name).unlink()
                diff = rag.read_db()["staged_diffs"][0]
                self.assertEqual((diff["replacesDoc"], [c.get("kind") for c in diff["conflicts"]]), (live, ["older"] if older else []))
                if older:
                    with self.assertRaises(rag.ApiError) as ctx:
                        rag.approve_diff(token("L3"), diff["id"])
                    self.assertEqual(ctx.exception.code, "CONFLICT_UNRESOLVED")

    def test_only_version_year_and_status_make_the_same_document(self) -> None:
        old = "Kennwörter haben 12 Zeichen."
        for live, name, replaced in (("Passwort-Richtlinie.md", "Passwort-Handbuch.md", None), ("Policy_v1.md", "Policy_v2.md", "Policy_v1.md"), ("Handbuch.md", "Handbuch_2026_final.md", "Handbuch.md"),
                                     ("2024.md", "2025.md", None), ("Policy_v1.md", "Handbuch_v2.md", None)):
            with self.subTest(name, live=live):
                fresh_db([(live, "§1 Zugang", "L1", old)])
                diff = rag.stage_document(token("L3"), doc_name=name, text="## §4 Lager\nPakete stehen im Keller neben der Heizung.\n")["diff"]
                self.assertEqual((diff["replacesDoc"], len(diff["removedChunkIds"])), (replaced, int(bool(replaced))))

    def test_the_inbox_proposes_the_reading_role_of_the_replaced_version(self) -> None:
        fresh_db([("Policy_v1.md", "§1 Boni", "L3", "Boni sind geheim.")])
        self.inbox_file("Policy_v2.md", "## §1 Boni\nBoni sind sehr geheim.\n")()
        diff = rag.read_db()["staged_diffs"][0]
        self.assertEqual((diff["replacesDoc"], diff["hunks"][0]["minRole"]), ("Policy_v1.md", "L3"))

    def test_two_first_versions_are_not_both_released_after_the_clock_ran_ahead(self) -> None:
        fresh_db([("Lager.md", "§1 Ort", "L1", "Pakete liegen im Lager.")])
        with staging.locked_db() as db:
            db["live_chunks"][0]["updatedAt"] = "2099-06-01T00:00:00.000Z"
        first, second = (rag.stage_document(token("L3"), doc_name=n, text=f"## §1 Zugang\nDer Zugang ist {t}.\n")["diff"]["id"] for n, t in (("Mail_v1.md", "frei"), ("Mail_v2.md", "offen")))
        rag.approve_diff(token("L3"), first)
        with self.assertRaises(rag.ApiError) as ctx:
            rag.approve_diff(token("L3"), second)
        self.assertEqual(ctx.exception.code, "STALE_DIFF")

    def test_a_hidden_version_that_stays_valid_is_named_at_approval(self) -> None:
        fresh_db([("Bonus_v1.md", "§1 Boni", "L3", "Boni sind geheim.")])
        diff = rag.stage_document(token("L2"), doc_name="Bonus_v2.md", text="## §1 Ort\nPakete liegen im Lager.\n")["diff"]
        self.assertEqual((diff["replacesDoc"], diff["conflicts"]), (None, []))
        with self.assertRaises(rag.ApiError) as ctx:
            rag.approve_diff(token("L3"), diff["id"])
        self.assertEqual(ctx.exception.code, "CONFLICTS_ADDED")
        self.assertIn("Bonus_v1.md", rag.read_db()["staged_diffs"][0]["conflicts"][0]["message"])
        rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")

    def test_a_conflict_does_not_hide_the_notice_about_unseen_sections(self) -> None:
        fresh_db([("Mail.md", "§1 Geltung", "L1", "Die Regel gilt für alle."), ("Mail.md", "§2 Archiv", "L3", "Postfächer werden 10 Jahre archiviert."), ("Mail.md", "§4 Revision", "L3", "Die Revision liest mit.")])
        diff = rag.stage_document(token("L2"), doc_name="Mail_Anhang.md", text="## §1 Geltung\nDie Regel gilt für alle.\n## §2 Archiv\nPostfächer werden 5 Jahre archiviert.\n")["diff"]
        with self.assertRaises(rag.ApiError):
            rag.approve_diff(token("L3"), diff["id"])
        self.assertEqual(sorted("nicht sichtbar" in c["message"] for c in rag.read_db()["staged_diffs"][0]["conflicts"]), [False, True])
        rag.approve_diff(token("L3"), diff["id"], override=True, override_reason="geprüft und gewollt")

    def test_a_file_is_read_again_once_its_name_is_free(self) -> None:
        fresh_db([("Mail.md", "§1 Zugang", "L1", "Der Zugang ist frei.")])
        sync = self.inbox_file("Mail.md", "Status: Entwurf\n\n## §1 Zugang\nDer Zugang ist gesperrt.\n")
        self.assertEqual(len(sync()["failed"]), 1)
        self.assertNotIn("Dokument", next(e["detail"] for e in rag.read_db()["audit_logs"] if e["action"] == "INBOX_FAILED"))  # L2 reads the audit
        rag.approve_diff(token("L3"), rag.stage_document(token("L3"), doc_name="Mail_v2.md", text="## §1 Zugang\nDer Zugang ist offen.\n")["diff"]["id"])
        self.assertEqual([s["file"] for s in sync()["staged"]], ["Mail.md"])

    def test_a_failed_file_does_not_take_the_draft_of_another_with_it(self) -> None:
        fresh_db([])
        sync = self.inbox_file("Mail+x.md", "## §1 Zugang\nDer Zugang ist gesperrt.\n")
        sync()
        rag.approve_diff(token("L3"), rag.stage_document(token("L3"), doc_name="Mail_x.md", text="## §1 Zugang\nDer Zugang ist frei.\n")["diff"]["id"], override=True, override_reason="geprüft und gewollt")
        self.inbox_file("Mail!x.md", "Status: Entwurf\n\n## §1 Zugang\nDer Zugang ist zu.\n")()
        sync()
        self.assertEqual(len([d for d in rag.read_db()["staged_diffs"] if d["replacesDoc"] == "Mail_x.md"]), 1)

    def test_a_stale_draft_never_comes_back_as_the_duplicate(self) -> None:
        fresh_db([])
        text = "## §7 Muster\nDas Muster liegt im Archiv.\n"
        first = rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text=text)["diff"]["id"]
        self.assertEqual(rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text=text)["diff"]["id"], first)
        rag.approve_diff(token("L3"), rag.stage_document(token("L3"), doc_name="Mail.md", text="## §1 Zugang\nDer Zugang ist frei.\n")["diff"]["id"])
        with self.assertRaises(rag.ApiError):
            rag.approve_diff(token("L3"), first)
        rag.approve_diff(token("L3"), rag.stage_document(token("L3"), doc_name="Mail_Anhang.md", text=text)["diff"]["id"])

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
