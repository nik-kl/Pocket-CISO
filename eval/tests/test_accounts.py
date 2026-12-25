"""Personal accounts: commands of engine/accounts.py and the checks both engines share (gateway part: test_production_start.py)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
import unittest

import helpers
import engine as rag
from engine.accounts import change
from engine.config import DB_PATH
from engine.store import accounts_intact, actor_for, locked_db


def session(role: str, email: str) -> str:
    payload = f"{role}.{int(time.time() * 1000) + 8 * 3600 * 1000 + 5}.{base64.urlsafe_b64encode(email.encode()).decode().rstrip('=')}"
    return f"{payload}.{hmac.new(helpers.SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()}"


class Accounts(unittest.TestCase):
    def setUp(self) -> None:
        helpers.fresh_db([("A.md", "§1", "L1", "Passwörter haben 14 Zeichen.")])
        with locked_db() as db:  # an installation that already has a signed audit log
            rag.append_audit(db, "system@pocket-ciso", "SYSTEM", "TEST", "t", "INFO")

    def refused(self, code: str, *args: str) -> None:
        before = DB_PATH.read_bytes()
        with self.assertRaises(rag.ApiError) as ctx:
            change(*args)
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(DB_PATH.read_bytes(), before)

    def test_addresses_are_unique_and_never_a_built_in_actor(self) -> None:
        change("add", "Eva.Muster@firma.at", "L2")
        self.refused("EXISTS", "add", "eva.muster@firma.at", "L3")
        self.refused("EXISTS", "add", "ciso@company.at", "L3")
        for bad in ("system@pocket-ciso", "eva", "évа@firma.at", "a b@firma.at", ""):
            self.refused("BAD_EMAIL", "add", bad, "L2")
        self.refused("NOT_FOUND", "lock", "someone@firma.at")

    def test_uploads_carry_the_person(self) -> None:
        change("add", "eva@firma.at", "L2")
        rag.stage_text(session("L2", "eva@firma.at"), title="Neu", target_doc="Backup.md", new_text="Backups werden täglich geprüft.", min_role="L1", author=None)
        self.assertIn("eva@firma.at", rag.read_db()["staged_diffs"][0]["author"])
        self.assertEqual(rag.read_db()["audit_logs"][-1]["actor"], "eva@firma.at")

    def test_accept_ends_the_sessions_of_an_entry_put_back(self) -> None:
        change("add", "eva@firma.at", "L2")
        old, tok = rag.read_db()["accounts"], session("L2", "eva@firma.at")
        time.sleep(0.02)  # the test session starts 5 ms ahead
        change("lock", "eva@firma.at")
        with locked_db() as db:
            db["accounts"] = old
        self.assertEqual(actor_for(rag.read_db(), tok)["role"], "L1")
        change("accept")
        self.assertEqual(actor_for(rag.read_db(), tok)["role"], "L1")
        self.assertEqual(actor_for(rag.read_db(), session("L2", "eva@firma.at"))["role"], "L2")

    def test_an_entry_signed_with_another_secret_needs_a_reset(self) -> None:
        change("add", "eva@firma.at", "L2")
        with locked_db() as db:
            db["accounts"][0]["sig"] = "0" * 64
        self.assertEqual(actor_for(rag.read_db(), session("L2", "eva@firma.at"))["role"], "L1")
        self.refused("ACCOUNTS_ALTERED", "reset", "eva@firma.at")
        change("accept")  # accepts the list, not the entry
        self.assertTrue(accounts_intact(rag.read_db()))
        self.assertEqual(actor_for(rag.read_db(), session("L2", "eva@firma.at"))["role"], "L1")
        self.refused("BAD_SIGNATURE", "unlock", "eva@firma.at")
        change("reset", "eva@firma.at")
        self.assertEqual(actor_for(rag.read_db(), session("L2", "eva@firma.at"))["email"], "eva@firma.at")


if __name__ == "__main__":
    unittest.main()
