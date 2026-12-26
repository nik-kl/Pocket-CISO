"""Old versions at a Python approval; a withdrawn document is out of every answer although vectors and facts of it remain."""
from __future__ import annotations

import json
import shutil
import unittest
from unittest import mock

from helpers import fresh_db, rag, stub_llm, token
from engine import history, inbox
from engine.store import locked_db

V1 = "## §1 Länge\nPasswörter müssen mindestens 12 Zeichen lang sein.\n\n## §2 Sperre\nKonten werden nach 5 Fehlversuchen gesperrt.\n"
QUESTION = "Wie viele Zeichen muss ein Passwort haben?"


class History(unittest.TestCase):
    def setUp(self) -> None:
        fresh_db([])
        self.addCleanup(shutil.rmtree, history.HISTORY_DIR, True)
        with locked_db() as db:
            rag.append_audit(db, "system@pocket-ciso", "SYSTEM", "LIVE_BASELINE", "x", "INFO", f"Bestand {rag.store.live_hash([])}")
        self.release("Passwort_v1.md", V1)

    def stage(self, name: str, text: str, replaces: str | None = None) -> str:
        return rag.stage_document(token("L3"), doc_name=name, text=text, min_role="L1", replaces=replaces)["diff"]["id"]

    def release(self, name: str, text: str, replaces: str | None = None) -> None:
        rag.approve_diff(token("L3"), self.stage(name, text, replaces), True, "für den Test freigegeben")

    def test_the_whole_replaced_version_is_kept(self) -> None:
        self.assertFalse(history.HISTORY_DIR.exists())  # a new document ends nothing
        self.release("Passwort_v2.md", V1.replace("12 Zeichen", "15 Zeichen"), "Passwort_v1.md")
        db = rag.read_db()
        entry = db["audit_logs"][-1]
        old = json.loads((history.HISTORY_DIR / f"{history.RECORDED.search(entry['detail'])[1]}.json").read_text(encoding="utf-8"))
        self.assertEqual((old["docName"], old["replacedBy"], old["endedBy"]), ("Passwort_v1.md", "Passwort_v2.md", entry["actor"]))
        self.assertEqual(sorted(c["content"][:9] for c in old["chunks"]), ["Konten we", "Passwörte"])  # with the unchanged section
        self.assertIn("12 Zeichen", json.dumps(old, ensure_ascii=False))
        self.assertEqual((history.problem(db["audit_logs"]), rag.store.recorded_live_hash(db)), ("", rag.store.live_hash(db["live_chunks"])))
        self.release("Passwort_v2.md", V1.split("\n\n")[0])  # a section ends: the log names it and still ends with the old version
        self.assertRegex(rag.read_db()["audit_logs"][-1]["detail"], "; 1 entfallen: ")
        self.assertTrue(history.RECORDED.search(rag.read_db()["audit_logs"][-1]["detail"]))

    def test_a_withdrawn_document_comes_back_with_its_role(self) -> None:
        with locked_db() as db:  # what the gateway writes (src/lib/db/history.ts)
            rag.append_audit(db, "ciso@company.at", "L3", "DOCUMENT_WITHDRAWN", "Tresor Vorstand.md", "SUCCESS", "2 Abschnitt(e) bis L3 außer Kraft; Begründung: gestrichen")
        text = "## §1 Code\nDer Tresorcode wird alle 30 Tage geändert.\n"
        self.assertEqual(inbox._inbox_role(rag.read_db(), "Tresor_Vorstand_v2.md"), "L3")
        self.assertEqual(inbox._inbox_role(rag.read_db(), "Kantine.md"), "L2")
        for role in ("", "L2"):
            diff = self.stage("Tresor Vorstand v3.md", text)
            with self.assertRaises(rag.ApiError) as ctx:
                rag.approve_diff(token("L3"), diff, min_role=role)
            self.assertEqual(ctx.exception.code, "ROLE_REASON_REQUIRED")
        rag.approve_diff(token("L3"), diff, override_reason="Der Inhalt ist jetzt für alle bestimmt")  # with a reason, on the record
        self.assertIn("Leserolle L1 trotz zurückgezogener Fassung bis L3 (Begründung: Der Inhalt", rag.read_db()["audit_logs"][-1]["detail"])

    def test_draft_of_a_withdrawn_document_is_stale(self) -> None:
        """The draft adds one section and names the unchanged ones nowhere: approved alone it would be a fragment."""
        diff = self.stage("Passwort_v2.md", V1 + "\n## §3 Tresor\nDer Tresor wird jeden Abend verschlossen.\n", "Passwort_v1.md")
        with locked_db() as db:  # the gateway withdraws v1 meanwhile
            db["live_chunks"] = []
        with self.assertRaises(rag.ApiError) as ctx:
            rag.approve_diff(token("L3"), diff, True, "für den Test freigegeben")
        self.assertEqual(ctx.exception.code, "STALE_DIFF")

    def test_withdrawal_while_an_import_runs(self) -> None:
        """The import read the document before it was withdrawn: it must not come back into force through the import."""
        def withdraw(*_: object) -> None:
            with locked_db() as db:
                if db["live_chunks"]:
                    db["live_chunks"] = []
                    rag.append_audit(db, "ciso@company.at", "L3", "DOCUMENT_WITHDRAWN", "Passwort_v1.md", "SUCCESS", "2 Abschnitt(e) bis L3 außer Kraft; Begründung: gestrichen")
        for text in (V1.replace("12 Zeichen", "15 Zeichen"), "## §9 Ganz anders\nDrohnen fliegen nur mit Genehmigung.\n"):
            fresh_db([])
            self.release("Passwort_v1.md", V1)
            with mock.patch("engine.staging.release_status", side_effect=lambda *a: None), \
                    mock.patch("engine.staging.engine_label", side_effect=lambda *a: withdraw() or "Test"):  # after the comparison, before the write
                with self.assertRaises(rag.ApiError) as ctx:
                    rag.approve_diff(token("L3"), self.stage("Passwort_v2.md", text, "Passwort_v1.md"), True, "für den Test freigegeben")
            self.assertEqual((ctx.exception.code, rag.read_db()["live_chunks"]), ("STALE_BASE", []))

    def test_no_approval_without_the_archive(self) -> None:
        diff = self.stage("Passwort_v2.md", V1.replace("12 Zeichen", "15 Zeichen"), "Passwort_v1.md")
        before = rag.read_db()
        with mock.patch("engine.history._atomic_write", side_effect=OSError("disk full")), self.assertRaises(OSError):
            rag.approve_diff(token("L3"), diff)
        self.assertEqual(rag.read_db(), before)

    def test_withdrawn_text_is_in_no_answer(self) -> None:
        with stub_llm("JA"):
            self.assertIn("12 Zeichen", json.dumps(rag.run_query(None, QUESTION), ensure_ascii=False))
            self.assertTrue(rag.VECTORS.vecs)
            with locked_db() as db:  # what the gateway does (src/lib/db/history.ts): vectors.json is not touched
                db["live_chunks"] = []
            for out in (rag.run_query(None, QUESTION), rag.run_fast(None, QUESTION)):
                self.assertNotIn("12 Zeichen", json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
