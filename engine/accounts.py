"""Personal accounts for L2 and L3, managed on the server (same .env as engine and gateway):

    npm run accounts -- add anna@firma.at L2      prints an initial password; the person sets an own one at the first login
    npm run accounts -- reset anna@firma.at       new initial password (forgotten password, or after a new POCKET_CISO_SECRET)
    npm run accounts -- lock|unlock anna@firma.at
    npm run accounts -- role anna@firma.at L3
    npm run accounts -- list
    npm run accounts -- accept                    after checking the list: accept it although it does not match the audit log

Changes apply at once, no restart; every one is in the audit log. Accounts are locked, never deleted.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import pwd
import re
import secrets
import sys
import time
from typing import Any

from .config import GENESIS, ApiError
from .store import account_signature, accounts_hash, accounts_intact, append_audit, audit_anchor, auth_secret, find_account, has_accounts, locked_db, read_db

EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}")


def _initial_password(account: dict[str, Any]) -> str:
    password = secrets.token_urlsafe(15)
    salt = secrets.token_bytes(16)
    # same scrypt parameters as crypto.scryptSync in src/lib/db/accounts.ts
    key = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=64).hex()
    account.update(salt=salt.hex(), hash=hmac.new(auth_secret().encode(), f"account-password|{key}".encode(), hashlib.sha256).hexdigest(), initialUntil=int(time.time() * 1000) + 7 * 86_400_000)
    return password


def change(command: str, email: str = "", role: str | None = None) -> str | None:
    """Applies one command; returns the initial password of add/reset."""
    email = email.strip().lower()
    password = None
    with locked_db() as db:
        logs = db["audit_logs"]
        if db["meta"].get("auditAnchor") != audit_anchor(len(logs), logs[-1]["hash"] if logs else GENESIS):
            raise ApiError(409, "ANCHOR", "Der Audit-Anker passt nicht. Entweder ist es ein anderes POCKET_CISO_SECRET als beim Gateway (dieselbe .env laden), oder das Audit-Log wurde verändert: dann prüfen und den Anker nach Abschnitt 8 der Betriebsanleitung neu setzen.")
        if command != "accept" and not accounts_intact(db):
            raise ApiError(409, "ACCOUNTS_ALTERED", "Die Kontenliste passt nicht zum Audit-Log. Zuerst mit list prüfen, dann accept.")
        actor = f"server:{pwd.getpwuid(os.getuid()).pw_name}"
        if command == "accept":
            accounts = db.get("accounts", [])
            bad = sorted({a["email"] for a in accounts if find_account(db, a["email"]) is not a})  # also the second of two entries
            lost = sorted({e["target"] for e in logs if e["action"] == "ACCOUNT_ADD"} - {a["email"] for a in accounts})
            if bad or lost or not accounts:  # a list with gaps could bring a shared password back
                raise ApiError(409, "ACCOUNTS_INCOMPLETE", f"So nicht bestätigbar, bitte Sicherung einspielen. Ungültig oder doppelt: {', '.join(bad) or 'keine'}. Fehlend: {', '.join(lost) or 'keine'}.")
            for a in accounts:  # an entry put back must not revive its old sessions
                a["since"] = int(time.time() * 1000)
                a["sig"] = account_signature(a)
            append_audit(db, actor, "SYSTEM", "ACCOUNT_ACCEPT", "accounts", "SUCCESS", f"Liste geprüft und bestätigt; Konten {accounts_hash(db)}")
            return None
        accounts = db.setdefault("accounts", [])
        account = next((a for a in accounts if a["email"] == email), None)
        if command == "add":
            if len(email) > 254 or not EMAIL.fullmatch(email):
                raise ApiError(400, "BAD_EMAIL", "Ungültige E-Mail-Adresse.")
            if account or any(u["email"] == email for u in db["users"]):
                raise ApiError(409, "EXISTS", f"{email} gibt es schon.")
            account = {"email": email, "role": role, "disabled": False}
            accounts.append(account)
        elif not account:
            raise ApiError(404, "NOT_FOUND", f"Kein Konto mit der Adresse {email}.")
        elif command != "reset" and find_account(db, email) is not account:  # never sign what somebody else wrote into the file
            raise ApiError(409, "BAD_SIGNATURE", "Die Signatur des Kontos ist ungültig (neues Secret oder veränderte Datei). Rolle prüfen, dann reset.")
        if command in ("add", "reset"):
            password = _initial_password(account)
        elif command == "role":
            if account["role"] != role and sum(a["role"] == account["role"] for a in accounts) == 1:  # the shared password would be back
                raise ApiError(409, "LAST_ACCOUNT", f"{email} ist das einzige Konto mit {account['role']}. Zuerst ein anderes dafür anlegen.")
            account["role"] = role
        else:
            account["disabled"] = command == "lock"
        account["since"] = int(time.time() * 1000)
        account["sig"] = account_signature(account)
        append_audit(db, actor, "SYSTEM", f"ACCOUNT_{command.upper()}", email, "SUCCESS",
                     f"Rolle {account['role']}, {'gesperrt' if account['disabled'] else 'aktiv'}; Konten {accounts_hash(db)}")
    return password


def main() -> int:
    p = argparse.ArgumentParser(prog="npm run accounts --", description="Persönliche Konten für L2 und L3")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("add", "reset", "lock", "unlock", "role", "list", "accept"):
        s = sub.add_parser(name)
        if name not in ("list", "accept"):
            s.add_argument("email")
        if name in ("add", "role"):
            s.add_argument("role", choices=["L2", "L3"])
    args = p.parse_args()
    try:
        if args.command == "list":
            db = read_db()
            for a in db.get("accounts", []):
                state = "ungültige Signatur" if find_account(db, a["email"]) is not a else "gesperrt" if a["disabled"] else "Startpasswort" if a["initialUntil"] else "aktiv"
                print(f"{a['email']}\t{a['role']}\t{state}")
            if not accounts_intact(db):
                print("ACHTUNG: Die Liste passt nicht zum Audit-Log, Anmeldungen sind gesperrt. Nach Prüfung: accept.")
            for role in ("L2", "L3"):
                if not has_accounts(db, role):
                    print(f"(gemeinsames Passwort)\t{role}\taktiv")
            return 0
        password = change(args.command, args.email, getattr(args, "role", None)) if args.command != "accept" else change("accept")
    except ApiError as e:
        print(f"Fehler: {e.error}", file=sys.stderr)
        return 1
    print(f"{args.command} {getattr(args, 'email', '')}: ausgeführt")
    if password:
        print(f"Startpasswort (nur jetzt sichtbar, 7 Tage gültig): {password}")
    if getattr(args, "role", None):
        print(f"Das gemeinsame Passwort für {args.role} gilt nicht mehr.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
