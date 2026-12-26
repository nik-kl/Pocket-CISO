"""Backup of the data folder while the system runs:  npm run backup -- <target folder> [--keep 14]

Writes <target>/pocket-ciso-data-<UTC time>.tgz plus its .sha256, unpacks the archive again and runs eval/restore_check.py on the
copy (audit chain, anchor, content hashes). Only after that check are archives beyond --keep removed. Exits 1 when it failed.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import ApiError, AUTH_SECRET_PATH, DATA_DIR, INBOX_DIR, LOCK_DIR
from .store import file_lock, read_db

ARCHIVE = re.compile(r"pocket-ciso-data-\d{8}T\d{6}Z\.tgz")
RESTORE_CHECK = Path(__file__).resolve().parent.parent / "eval" / "restore_check.py"


def _write_archive(path: Path) -> None:
    with file_lock():  # engine and gateway write under this lock: database and vectors belong together
        read_db()  # raises on a lost or damaged database
        state = {p.name: p.read_bytes() for p in sorted(DATA_DIR.iterdir()) if p.is_file() and p != AUTH_SECRET_PATH and p.suffix != ".tmp"}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # policy texts of all roles: owner-only
    with os.fdopen(fd, "wb") as fh:
        with tarfile.open(fileobj=fh, mode="w:gz") as tar:
            for name, data in state.items():
                info = tarfile.TarInfo(f"data/{name}")
                info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
                tar.addfile(info, io.BytesIO(data))
            for sub in sorted(p for p in DATA_DIR.iterdir() if p.is_dir() and not p.name.startswith(LOCK_DIR.name)):
                tar.add(sub, f"data/{sub.name}", filter=lambda i: i if i.isfile() or i.isdir() or i.islnk() else None)  # no symlinks
        fh.flush()
        os.fsync(fh.fileno())


def _check(path: Path) -> str:
    """Unpacks the archive as written and runs the restore check on it; "" when it passed."""
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".pruefung-") as tmp:
        with tarfile.open(path) as tar:
            tar.extractall(tmp, filter="data")
        run = subprocess.run([sys.executable, str(RESTORE_CHECK)], env={**os.environ, "POCKET_CISO_DATA_DIR": str(Path(tmp) / "data")},
                             capture_output=True, text=True)
    return "" if run.returncode == 0 else ((run.stdout + run.stderr).strip().splitlines() or ["Prüfung ohne Ausgabe beendet"])[-1]


def backup(target: Path, keep: int) -> Path:
    target = target.resolve()
    if target.is_relative_to(DATA_DIR.resolve()):
        raise ApiError(400, "BAD_TARGET", "Der Zielordner darf nicht im Datenordner liegen.")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    final = target / f"pocket-ciso-data-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.tgz"
    part = final.with_name(f"{final.name}.unfertig")
    try:
        _write_archive(part)
        why = _check(part)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    if why:  # kept for a look, never counted as a backup
        bad = final.with_name(f"{final.name}.fehlerhaft")
        os.replace(part, bad)
        raise ApiError(500, "BACKUP_CHECK_FAILED", f"{why} (Archiv: {bad})")
    with open(part, "rb") as fh:
        digest = hashlib.file_digest(fh, "sha256").hexdigest()
    final.with_name(f"{final.name}.sha256").write_text(f"{digest}  {final.name}\n", encoding="utf-8")
    os.replace(part, final)
    for old in sorted((p for p in target.iterdir() if ARCHIVE.fullmatch(p.name)), reverse=True)[keep:]:
        old.unlink()
        old.with_name(f"{old.name}.sha256").unlink(missing_ok=True)
    return final


def main() -> int:
    ap = argparse.ArgumentParser(prog="npm run backup --", description="Sicherung des Datenordners im laufenden Betrieb")
    ap.add_argument("target", type=Path, help="Zielordner, am besten auf einem anderen Datenträger")
    ap.add_argument("--keep", type=int, default=14, help="so viele geprüfte Sicherungen behalten (Standard 14)")
    args = ap.parse_args()
    if args.keep < 1:
        ap.error("--keep muss mindestens 1 sein")
    try:
        path = backup(args.target, args.keep)
    except (ApiError, OSError, tarfile.TarError) as e:
        print(f"SICHERUNG FEHLGESCHLAGEN: {e}", file=sys.stderr)
        return 1
    print(f"Gesichert und geprüft: {path} ({path.stat().st_size / 1e6:.1f} MB)")
    if not INBOX_DIR.resolve().is_relative_to(DATA_DIR.resolve()):
        print(f"Nicht enthalten: der Eingangsordner {INBOX_DIR} liegt außerhalb des Datenordners.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
