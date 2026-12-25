"""One rule for one thing from import to answer: dates, table rows, durations, section numbers, limits that say so (invented texts)."""
from __future__ import annotations

import json
import subprocess
import unittest

from helpers import rag, split_sentences
from engine import inbox, staging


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


if __name__ == "__main__":
    unittest.main()
