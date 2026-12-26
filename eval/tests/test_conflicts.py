"""Conflict check at import: the draft says how many similar places the model did not judge (invented texts)."""
from __future__ import annotations

import unittest
from unittest import mock

from helpers import fresh_db, rag, token
from engine import staging
from engine.search import lexical


class ModelCalls(unittest.TestCase):
    ROOMS = ("Archiv", "Aufzug", "Drucker", "Fuhrpark", "Garten", "Heizung", "Kantine", "Lager", "Labor", "Werkstatt")
    NOTE = "ähnliche Stelle(n) nur nach Regeln verglichen, nicht von der KI"

    def setUp(self) -> None:
        lexical._LEX_CACHE = None
        rag.reset_query_caches()

    def staged(self, live: list[str], new: list[str], reply: str | None = '{"has_conflict": false}', model: str | None = "stub") -> tuple[dict, int]:
        """The diff and the number of pairs the model was asked about; section n is similar to live document n only."""
        asked: list[str] = []

        def chat(system: str, user: str, **_: object) -> str | None:
            if system != staging.CONFLICT_SYSTEM:
                return "NEIN"
            asked.append(user)
            return reply
        fresh_db([(f"Haus{n}.md", f"§1 {w}", "L1", t) for n, (w, t) in enumerate(zip(self.ROOMS, live))])
        with mock.patch.object(rag.OLLAMA, "llm_model", return_value=model), mock.patch.object(rag.OLLAMA, "chat", side_effect=chat), \
                mock.patch.object(staging, "params_for", return_value={"conflict_sim": 0.6, "align": 0.35}):
            diff = rag.stage_document(token("L3"), doc_name="Neu.md", text="".join(f"## {n} {w}\n{t}\n" for n, (w, t) in enumerate(zip(self.ROOMS, new), 1)))["diff"]
        return diff, len(asked)

    def test_pairs_beyond_the_calls_are_named(self) -> None:
        text = "{0}raum und {0}tür und {0}fenster bleiben {1}."
        diff, asked = self.staged([text.format(w, "offen") for w in self.ROOMS], [text.format(w, "zu") for w in self.ROOMS])
        self.assertEqual((asked, diff["conflicts"]), (8, []))
        self.assertIn(f"2 {self.NOTE}", diff["summary"])

    def test_the_findings_do_not_depend_on_the_note(self) -> None:
        """Rules find the same conflicts with a model that denies everything, with one that is silent, and without one; found pairs are no gap."""
        text = "Die Wartung für {0} und {0}raum erfolgt nach {1} Stunden."
        live, new = [text.format(w, n + 10) for n, w in enumerate(self.ROOMS)], [text.format(w, n + 50) for n, w in enumerate(self.ROOMS)]
        seen = []
        for reply, model in (('{"has_conflict": false}', "stub"), (None, "stub"), (None, None)):
            diff, _ = self.staged(live, new, reply, model)
            self.assertNotIn(self.NOTE, diff["summary"])
            self.assertIn("6 von 10 Konflikt(en) gezeigt", diff["summary"])
            seen.append([(c["docName"], c["quote"], c["message"], c["similarity"], c["verifiedBy"]) for c in diff["conflicts"]])
        self.assertEqual(seen, [seen[0]] * 3)

    def test_a_call_without_a_reply_is_named_too(self) -> None:
        diff, asked = self.staged(["Fenster bleiben nachts offen."], ["Fenster bleiben nachts zu."], None)
        self.assertEqual(asked, 1)
        self.assertIn(f"1 {self.NOTE}", diff["summary"])

    def test_no_note_without_a_gap(self) -> None:
        a, b = ["Fenster bleiben nachts offen."], ["Fenster bleiben nachts zu."]
        for args in ((a, b), (a, a, None), (a, b, None, None)):  # judged; the same text; no model at all
            self.assertNotIn(self.NOTE, self.staged(*args)[0]["summary"])

    def test_the_model_is_only_asked_where_its_verdict_counts(self) -> None:
        """Little in common and no shared unit: a yes of the model would be dropped, so the call is spared; the draft stays the same."""
        yes = '{"has_conflict": true, "severity": "High", "explanation": "x", "conflicting_quote": "x"}'
        near = "Schlüssel für Archiv, Labor und Lager verwahrt {} im Tresor."
        for live, new, calls in ((near.format("die Pforte"), near.format("der Empfang"), 1),
                                 ("Archiv, Labor und Lager reinigt die Pforte wöchentlich.", "Schlüssel für Archiv und Lager verwahrt der Empfang.", 0)):
            overlap = staging.topical_overlap(new, live)
            self.assertEqual(overlap >= 0.7, bool(calls), overlap)
            self.assertGreaterEqual(overlap, 0.25)  # the scan does compare them
            verdicts = []
            with mock.patch.object(rag.OLLAMA, "llm_model", return_value="stub"), mock.patch.object(rag.OLLAMA, "chat", side_effect=lambda *_, **__: verdicts.append(1) or yes):
                out, _ = staging.check_conflict({"doc": "A", "section": "§1", "text": new}, {"doc": "B", "section": "§1", "text": live})
            self.assertEqual((len(verdicts), out["has_conflict"]), (calls, bool(calls)))


if __name__ == "__main__":
    unittest.main()
