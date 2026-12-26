"""Backup while the system runs."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, fresh_db, rag
from engine import backup, history
from engine.store import locked_db

PASSWORD = ("Passwort.md", "§1 Länge", "L1", "Passwörter müssen mindestens 14 Zeichen lang sein.")


class Backup(unittest.TestCase):
    def setUp(self) -> None:
        self.good_db()
        (rag.DATA_DIR / ".auth-secret").write_text("geheim", encoding="utf-8")
        self.inbox = rag.DATA_DIR / "inbox"
        self.inbox.mkdir(exist_ok=True)
        (self.inbox / "Neu.md").write_text("Text", encoding="utf-8")
        if not (self.inbox / "Verweis.md").is_symlink():
            (self.inbox / "Verweis.md").symlink_to("/etc/hostname")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "ziel"

    def test_archive_is_complete_private_and_has_a_checksum(self) -> None:
        path = backup.backup(self.target, 3)
        with tarfile.open(path) as tar:
            names = tar.getnames()
        self.assertEqual(sorted(names), ["data/inbox", "data/inbox/Neu.md", "data/pocket-ciso-db.json"])  # no secret, no link
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sorted(p.name for p in self.target.iterdir()), [path.name, f"{path.name}.sha256"])
        self.assertIn(path.name, (self.target / f"{path.name}.sha256").read_text(encoding="utf-8"))

    def test_only_a_checked_backup_replaces_older_ones(self) -> None:
        self.target.mkdir()
        old = [self.target / f"pocket-ciso-data-2026010{n}T000000Z.tgz" for n in (1, 2, 3)]
        for p in [*old, self.target / "urlaub.tgz"]:
            p.write_bytes(b"x")
        db = rag.read_db()
        db["audit_logs"][0]["detail"] = "geändert"
        rag.write_db(db)
        with self.assertRaises(rag.ApiError) as ctx:
            backup.backup(self.target, 2)
        self.assertIn("Audit-Kette gebrochen", ctx.exception.error)
        self.assertTrue(all(p.exists() for p in old))
        self.assertEqual(len(list(self.target.glob("*.fehlerhaft"))), 1)
        self.good_db()
        new = backup.backup(self.target, 2)
        self.assertEqual([p.exists() for p in [*old, new, self.target / "urlaub.tgz"]], [False, False, True, True, True])

    def good_db(self) -> None:
        fresh_db([PASSWORD])
        with locked_db() as db:
            rag.append_audit(db, "system@pocket-ciso", "SYSTEM", "TEST", "t", "INFO")

    def test_old_versions_come_back_from_the_backup(self) -> None:
        self.addCleanup(shutil.rmtree, history.HISTORY_DIR, True)
        with locked_db() as db:
            note = history.archive(db["live_chunks"], {PASSWORD[0]}, "ciso@company.at", "Passwort_v2.md")
            rag.append_audit(db, "ciso@company.at", "L3", "APPROVED_AND_MERGED", "Passwort_v2.md", "SUCCESS", f"1 Chunk(s) live{note}")
        [old] = history.HISTORY_DIR.glob("*.json")
        with tarfile.open(backup.backup(self.target, 3)) as tar:
            self.assertEqual(tar.extractfile(f"data/history/{old.name}").read(), old.read_bytes())
        old.unlink()
        with self.assertRaises(rag.ApiError) as ctx:
            backup.backup(self.target, 3)
        self.assertIn("Alte Fassung zu", ctx.exception.error)

    def test_command_fails_loudly(self) -> None:
        run = lambda target: subprocess.run([sys.executable, "-m", "engine.backup", str(target)], cwd=ROOT, env=dict(os.environ), capture_output=True, text=True)  # noqa: E731
        self.assertEqual(run(self.target).returncode, 0)
        inside = run(rag.DATA_DIR / "sicherung")
        self.assertEqual((inside.returncode, (rag.DATA_DIR / "sicherung").exists()), (1, False))
        (rag.DATA_DIR / "pocket-ciso-db.json").write_text("{", encoding="utf-8")
        broken = run(self.target)
        self.assertEqual(broken.returncode, 1)
        self.assertIn("SICHERUNG FEHLGESCHLAGEN", broken.stderr)

if __name__ == "__main__":
    unittest.main()
