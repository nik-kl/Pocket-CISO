"""Conflict check at import: which sentences the model sees, when its yes counts, who gets the few calls, how often something happens (invented texts)."""
from __future__ import annotations

import json
import unittest
from unittest import mock

from helpers import fresh_db, rag, token
from conflict_pairs import ALIKE, CONTRADICTIONS
from engine import staging
from engine.config import HASH_ID
from engine.llm import hash_embed
from engine.search import lexical


YES = {"has_conflict": True, "severity": "High", "explanation": "Das passt nicht zusammen."}


def rules_seen(user: str) -> list[str]:
    """The two sentences of the prompt."""
    return [line.split("): ", 1)[1] for line in user.split("\n") if line.startswith("Regel ")]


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


class Sentences(unittest.TestCase):
    def test_the_disputed_sentences_are_the_closest(self) -> None:
        got = staging._closest_sentences([(a, b) for _, a, _, b, *_ in CONTRADICTIONS], HASH_ID)
        for (*_, in_a, in_b), (x, y) in zip(CONTRADICTIONS, got):
            self.assertIn(in_a, x)
            self.assertIn(in_b, y)

    def test_a_shared_sentence_is_not_the_one_in_dispute(self) -> None:
        same = "Verstöße werden der Personalabteilung gemeldet."
        got = staging._closest_sentences([(f"{same} Türen bleiben zu.", f"{same} Türen bleiben offen."), (same, same)], HASH_ID)
        self.assertEqual(got, [("Türen bleiben zu.", "Türen bleiben offen."), None])

    def test_alike_is_no_conflict_for_the_rules(self) -> None:
        self.assertGreaterEqual(len(ALIKE), 20)
        wrong = [a for _, a, _, b in ALIKE if staging._rule_conflict(a, b)["has_conflict"]]
        self.assertEqual(wrong, ["Die Datenbank wird stündlich gesichert."])  # known: backup and test of the restore share too many words


class Verdict(unittest.TestCase):
    A = {"doc": "Neu.md", "section": "§1 Türen", "text": "Türen bleiben „immer“ zu."}
    B = {"doc": "Alt.md", "section": "§2 Türen", "text": "Türen bleiben tagsüber offen."}

    def verdict(self, reply: dict | str | None) -> dict | None:
        with mock.patch.object(rag.OLLAMA, "chat", return_value=json.dumps(reply) if isinstance(reply, dict) else reply):
            return staging.check_conflict(self.A, self.B)

    def test_a_yes_needs_a_verbatim_quote_from_both(self) -> None:
        good = {**YES, "quote_a": 'bleiben "immer" zu', "quote_b": "Türen bleiben tagsüber offen."}  # other quotation marks are the same words
        out = self.verdict(good)
        self.assertEqual((out["has_conflict"], out["conflicting_quote"]), (True, self.B["text"]))
        for bad in ({"quote_a": "Türen sind immer geschlossen"}, {"quote_b": None}, {"quote_b": "Türen"}, {"quote_b": good["quote_a"]}, {"quote_a": "leiben immer zu"}):
            self.assertIsNone(self.verdict({**good, **bad}), bad)

    def test_a_no_needs_none_and_nonsense_is_no_verdict(self) -> None:
        self.assertFalse(self.verdict({"has_conflict": False})["has_conflict"])
        for reply in (None, "vielleicht", {"has_conflict": "ja"}):
            self.assertIsNone(self.verdict(reply))


class Import(unittest.TestCase):
    ROOMS = ("Archiv", "Aufzug", "Drucker", "Fuhrpark", "Garten", "Heizung", "Kantine", "Lager", "Labor", "Werkstatt")

    def setUp(self) -> None:
        lexical._LEX_CACHE = None
        rag.reset_query_caches()

    def staged(self, live: list, text: str, chat) -> tuple[dict, list[list[str]]]:
        """The diff and the sentence pairs the model was asked about."""
        asked: list[list[str]] = []

        def reply(system: str, user: str, **_: object) -> str | None:
            if system != staging.CONFLICT_SYSTEM:
                return "NEIN"
            asked.append(rules_seen(user))
            return chat(*asked[-1])
        fresh_db(live)
        with mock.patch.object(rag.OLLAMA, "llm_model", return_value="stub"), mock.patch.object(rag.OLLAMA, "chat", side_effect=reply):
            return rag.stage_document(token("L3"), doc_name="Neu.md", text=text)["diff"], asked

    def test_few_shared_words_reach_the_model_and_its_yes_counts(self) -> None:
        # one rule among others: the sections share too few words for the rules, not for the vectors (threshold of the offline vectors lowered)
        text = "Räume werden gelüftet. Pflanzen gießt der Hausdienst. Müll wird getrennt. Fenster bleiben nachts geschlossen. Licht wird ausgeschaltet."
        old = "Gäste parken hinten. Fahrräder stehen im Hof. Fenster bleiben nachts gekippt. Pakete nimmt die Pforte an. Schlüssel hängen im Büro."
        self.assertFalse(staging._rule_conflict(text, old)["has_conflict"])
        yes = lambda a, b: json.dumps({**YES, "quote_a": a, "quote_b": b})  # noqa: E731
        with mock.patch.object(staging, "params_for", return_value={"conflict_sim": 0.05, "align": 0.35}):
            diff, asked = self.staged([("Haus.md", "§1 Haus", "L1", old)], f"## §1 Haus\n{text}\n", yes)
            self.assertEqual(asked, [["Fenster bleiben nachts geschlossen.", "Fenster bleiben nachts gekippt."]])
            conflict, = diff["conflicts"]
            self.assertEqual((conflict["verifiedBy"], conflict["quote"]), ("llm", "Fenster bleiben nachts gekippt."))
            diff, _ = self.staged([("Haus.md", "§1 Haus", "L1", old)], f"## §1 Haus\n{text}\n", lambda a, b: json.dumps({**YES, "quote_a": a, "quote_b": "erfunden"}))
        self.assertEqual(diff["conflicts"], [])
        self.assertIn("1 ähnliche Stelle(n) nur nach Regeln verglichen", diff["summary"])

    def test_the_calls_go_to_the_most_similar_pairs_and_the_rest_is_named(self) -> None:
        live = [(f"Haus{n}.md", f"§1 {w}", "L1", f"{w}raum und {w}tür bleiben nachts offen.") for n, w in enumerate(self.ROOMS)]
        new = [f"{w}raum und {w}tür bleiben nachts zu {' '.join(f'{w}{i}wort' for i in range(9 - n))}.".replace(" .", ".") for n, w in enumerate(self.ROOMS)]  # the later, the more alike
        with mock.patch.object(staging, "params_for", return_value={"conflict_sim": 0.45, "align": 0.35}):
            diff, asked = self.staged(live, "".join(f"## {n} {w}\n{t}\n" for n, (w, t) in enumerate(zip(self.ROOMS, new), 1)), lambda a, b: '{"has_conflict": false}')
        sims = {(a, b): float(hash_embed(a) @ hash_embed(b)) for a in new for *_, b in live}
        best = [p for p in sorted(sims, key=lambda p: -sims[p])[:staging.CONFLICT_CALLS]]
        self.assertEqual([sims[tuple(p)] for p in asked], [sims[p] for p in best])
        self.assertRegex(diff["summary"], r"[1-9]\d* ähnliche Stelle\(n\) nur nach Regeln verglichen, nicht von der KI")
        self.assertEqual(diff["conflicts"], [])

    def test_equal_sections_cost_no_call_and_without_a_model_nothing_is_missing(self) -> None:
        same = "Fenster bleiben nachts geschlossen."
        diff, asked = self.staged([("Haus.md", "§1 Haus", "L1", same)], f"## §1 Haus\n{same}\n", lambda a, b: None)
        self.assertEqual((asked, "ähnliche Stelle" in diff["summary"]), ([], False))
        fresh_db([("Haus.md", "§1 Haus", "L1", "Fenster bleiben nachts offen.")])
        self.assertNotIn("ähnliche Stelle", rag.stage_document(token("L3"), doc_name="Neu.md", text=f"## §1 Haus\n{same}\n")["diff"]["summary"])


if __name__ == "__main__":
    unittest.main()
