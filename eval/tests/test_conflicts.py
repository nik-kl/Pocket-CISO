"""Conflict check at import: how often something happens, and who gets the few model calls (invented texts)."""
from __future__ import annotations

import unittest
from unittest import mock

from helpers import fresh_db, rag, token
from engine import staging
from engine.llm import hash_embed
from engine.search import lexical


class Frequencies(unittest.TestCase):
    def test_the_same_interval_in_other_words(self) -> None:
        for minutes, texts in ((518400, ("jährlich", "jährlichen", "einmal jährlich", "jedes Jahr", "einmal im Jahr", "alle 12 Monate", "once a year", "Jaehrlich")),
                               (259200, ("halbjährlich", "zweimal jährlich", "2x jährlich", "alle sechs Monate", "zweimal pro Jahr", "twice a year", "every 6 months")),
                               (129600, ("vierteljährlich", "Quartalsweise", "alle 90 Tage", "jedes Quartal", "quarterly", "alle drei Monate"))):
            for text in texts:
                self.assertEqual(list(staging._intervals(f"Das wird {text} geprüft.")), [minutes], text)

    def test_a_period_or_another_word_is_no_frequency(self) -> None:
        for text in ("innerhalb von 24 Stunden", "nachträglich", "alle Mitarbeitenden", "10 Tage pro Jahr", "seit einem Jahr", "alltäglich"):
            self.assertEqual(staging._intervals(text), {}, text)

    def test_different_frequencies_on_one_topic_are_a_conflict(self) -> None:
        out = staging._rule_conflict("Konten werden halbjährlich geprüft.", "Konten werden jährlich geprüft.")
        self.assertTrue(out["has_conflict"])
        self.assertIn("neu halbjährlich ↔ bestehend jährlich", out["explanation"])
        self.assertFalse(staging._rule_conflict("Konten werden quartalsweise geprüft.", "Konten werden alle 90 Tage geprüft.")["has_conflict"])


class ModelCalls(unittest.TestCase):
    ROOMS = ("Archiv", "Aufzug", "Drucker", "Fuhrpark", "Garten", "Heizung", "Kantine", "Lager", "Labor", "Werkstatt")

    def setUp(self) -> None:
        lexical._LEX_CACHE = None
        rag.reset_query_caches()

    def staged(self, live: list[str], new: list[str], reply: str | None = '{"has_conflict": false}') -> tuple[str, list[list[str]]]:
        """The summary of the diff and the pairs of texts the model was asked about."""
        asked: list[list[str]] = []

        def chat(system: str, user: str, **_: object) -> str | None:
            if system != staging.CONFLICT_SYSTEM:
                return "NEIN"
            asked.append([line.split("): ", 1)[1] for line in user.split("\n") if line.startswith("Regel ")])
            return reply
        fresh_db([(f"Haus{n}.md", f"§1 {w}", "L1", t) for n, (w, t) in enumerate(zip(self.ROOMS, live))])
        with mock.patch.object(rag.OLLAMA, "llm_model", return_value="stub"), mock.patch.object(rag.OLLAMA, "chat", side_effect=chat):
            diff = rag.stage_document(token("L3"), doc_name="Neu.md", text="".join(f"## {n} {w}\n{t}\n" for n, (w, t) in enumerate(zip(self.ROOMS, new), 1)))["diff"]
        self.assertEqual(diff["conflicts"], [])
        return diff["summary"], asked

    def test_they_go_to_the_most_similar_pairs_and_the_rest_is_named(self) -> None:
        live = [f"{w}raum und {w}tür bleiben nachts offen." for w in self.ROOMS]
        new = [f"{w}raum und {w}tür bleiben nachts zu{''.join(f' {w}{i}wort' for i in range(9 - n))}." for n, w in enumerate(self.ROOMS)]  # the later, the more alike
        summary, asked = self.staged(live, new)
        sim = lambda p: float(hash_embed(p[0]) @ hash_embed(p[1]))  # noqa: E731
        pairs = [(a, b) for a in new for b in sorted(live, key=lambda b: -sim((a, b)))[:3] if sim((a, b)) >= 0.30 and staging.topical_overlap(a, b) >= 0.25]
        self.assertGreater(len(pairs), staging.CONFLICT_CALLS)
        self.assertEqual([sim(p) for p in asked], sorted(map(sim, pairs), reverse=True)[:staging.CONFLICT_CALLS])
        self.assertIn(f"{len(pairs) - staging.CONFLICT_CALLS} ähnliche Stelle(n) nur nach Regeln verglichen, nicht von der KI", summary)

    def test_a_call_without_a_reply_is_named_too(self) -> None:
        summary, asked = self.staged(["Fenster bleiben nachts offen."], ["Fenster bleiben nachts zu."], None)
        self.assertEqual(len(asked), 1)
        self.assertIn("1 ähnliche Stelle(n) nur nach Regeln verglichen", summary)

    def test_equal_text_costs_no_call(self) -> None:
        summary, asked = self.staged(["Fenster bleiben nachts zu."], ["Fenster bleiben nachts zu."])
        self.assertEqual((asked, "ähnliche Stelle" in summary), ([], False))

    def test_without_a_model_nothing_is_missing(self) -> None:
        fresh_db([("Haus.md", "§1 Haus", "L1", "Fenster bleiben nachts offen.")])
        self.assertNotIn("ähnliche Stelle", rag.stage_document(token("L3"), doc_name="Neu.md", text="## §1 Haus\nFenster bleiben nachts zu.\n")["diff"]["summary"])


if __name__ == "__main__":
    unittest.main()
