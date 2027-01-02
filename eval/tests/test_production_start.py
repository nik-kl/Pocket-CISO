"""Production start: the gateway refuses the demo passwords. Runs the real Next.js build (skipped without `npm run build`)."""
from __future__ import annotations

import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

import helpers  # noqa: F401  (sys.path, test env)
import eval as ev

NEXT = ev.ROOT / "node_modules" / ".bin" / "next"


@unittest.skipUnless((ev.ROOT / ".next" / "BUILD_ID").exists() and NEXT.exists(), "needs npm run build")
class ProductionStart(unittest.TestCase):
    @contextmanager
    def gateway(self, passwords: dict[str, str], engine: bool = False, **extra_env: str):
        """Starts the gateway in production mode with these role passwords, alone or with the Python engine (no models: rules only);
        yields post(payload) and the data dir."""
        with tempfile.TemporaryDirectory() as tmp:
            env = {**ev.base_env(Path(tmp), "node"), "NODE_ENV": "production", "PYTHON_BACKEND_URL": ev.DEAD_URL,
                   "POCKET_CISO_L2_PASSWORD": passwords["L2"], "POCKET_CISO_L3_PASSWORD": passwords["L3"], **extra_env}
            port, procs = ev.free_port(), []
            if engine:
                behind = ev.free_port()
                env["PYTHON_BACKEND_URL"] = f"http://127.0.0.1:{behind}"
            procs.append(ev.start([str(NEXT), "start", "-p", str(port), "-H", "127.0.0.1"], env, ev.ROOT, Path(tmp) / "next.log"))

            def post(payload: dict, token: str | None = None) -> tuple[int, dict]:
                auth = {"Authorization": f"Bearer {token}"} if token else {}
                req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json", **auth}, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=30) as r:
                        return r.status, json.loads(r.read())
                except urllib.error.HTTPError as e:
                    with e:
                        return e.code, json.loads(e.read() or b"{}")
            try:
                ev.wait_http(f"http://127.0.0.1:{port}/api/v1")
                self.base = f"http://127.0.0.1:{port}"
                if engine:  # after the gateway: it creates the database
                    procs.append(ev.start([sys.executable, "-c", f"import uvicorn; from engine import api; uvicorn.run(api.app, host='127.0.0.1', port={behind}, log_level='warning')"], env, ev.ROOT, Path(tmp) / "python.log"))
                    ev.wait_http(f"http://127.0.0.1:{behind}/health")
                yield post, Path(tmp) / "data"
            finally:
                for proc in procs:
                    ev.stop(proc)

    def login(self, passwords: dict[str, str], password: str, payload: dict | None = None) -> tuple[int, dict]:
        """Logs in as L2 (or sends `payload`) on a fresh gateway with these role passwords."""
        with self.gateway(passwords) as (post, _):
            return post(payload or {"action": "authenticate", "role": "L2", "password": password})

    def test_demo_passwords_are_refused_and_proper_ones_log_in(self) -> None:
        status, body = self.login({"L2": "admin2026", "L3": "ciso2026"}, "admin2026")  # the demo logins of the README
        self.assertEqual((status, body.get("ok"), body.get("code")), (503, False, "AUTH_CONFIG_MISSING"))
        self.assertNotIn("token", body)
        status, body = self.login(ev.PASSWORDS, ev.PASSWORDS["L2"])  # control: the same start with real passwords logs in
        self.assertEqual((status, body.get("ok")), (200, True))

    def test_production_offers_no_demo_and_names_no_foreign_ticket_system(self) -> None:
        with self.gateway(ev.PASSWORDS) as (post, _):
            with urllib.request.urlopen(f"{self.base}/api/v1", timeout=30) as r:
                self.assertIs(json.loads(r.read())["demo"], False)
            ticket = post({"action": "create_ticket", "question": "Gilt das auch im Lager?", "reason": "LOW_CONFIDENCE"})[1]["ticket"]
            self.assertEqual(ticket["system"], "intern")  # nothing is sent anywhere

    def test_lone_surrogate_is_refused_at_the_gateway(self) -> None:
        status, body = self.login(ev.PASSWORDS, "", {"action": "create_ticket", "question": "abc\ud83d", "reason": "LOW"})
        self.assertEqual((status, body.get("code")), (400, "BAD_UNICODE"))  # half an emoji, sent without login

    def test_cut_audit_tail_is_not_re_signed(self) -> None:
        with self.gateway(ev.PASSWORDS) as (post, data):
            for _ in range(3):
                self.assertEqual(post({"action": "authenticate", "role": "L2", "password": ev.PASSWORDS["L2"]})[0], 200)
            path = data / "pocket-ciso-db.json"
            db = json.loads(path.read_text(encoding="utf-8"))
            anchor = db["meta"]["auditAnchor"]
            db["audit_logs"] = db["audit_logs"][:2]  # someone with file access cuts the tail
            path.write_text(json.dumps(db), encoding="utf-8")
            post({"action": "authenticate", "role": "L2", "password": "wrong"})  # any append (a failed login is enough)
            db = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(db["meta"]["auditAnchor"], anchor)  # not silently re-signed over the shortened log
            self.assertIn("ANCHOR_BROKEN", [e["action"] for e in db["audit_logs"]])

    def test_cut_inbox_document_is_reported_and_needs_an_override(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            inbox = data.parent / "inbox"
            inbox.mkdir(exist_ok=True)
            (inbox / "Langes_Handbuch.md").write_text("".join(f"## §{n} Regel {n}\nRegel {n} gilt ab Stufe {n}.\n\n" for n in range(1, 1006)), encoding="utf-8")
            l2 = post({"action": "authenticate", "role": "L2", "password": ev.PASSWORDS["L2"]})[1]["token"]
            l3 = post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["token"]
            status, body = post({"action": "sync_inbox"}, l2)
            staged = body["report"]["staged"]
            self.assertEqual((status, staged[0].get("truncated")), (200, "1000 von 1005 Abschnitten"))
            status, body = post({"action": "approve", "diffId": staged[0]["diffId"]}, l3)
            self.assertEqual((status, body.get("code")), (409, "CONFLICT_UNRESOLVED"))

    def test_diffs_and_conflicts_follow_the_reading_role(self) -> None:
        """A diff is shown to roles that may read both the new and the replaced text; a conflict, to roles that may read its quote."""
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}

            def stage(doc: str, text: str, role: str, approve: bool = False) -> dict:
                diff = post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": text, "minRole": role}, tok["L3"])[1]["diff"]
                if approve:
                    self.assertEqual(post({"action": "approve", "diffId": diff["id"]}, tok["L3"])[0], 200)
                return diff

            def seen_by_l2() -> str:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok['L2']}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.dumps(json.loads(r.read())["diffs"], ensure_ascii=False)

            stage("Tresor.md", "## §1 Notfallzugang\nNotfallzugang Administratorkonten Tresor GAMMA wird nach 12 Stunden gesperrt.", "L3", approve=True)
            diff = stage("Konten.md", "## §1 Sperre\nNotfallzugang Administratorkonten Tresor wird nach 48 Stunden gesperrt.", "L2")
            self.assertEqual([c["minRole"] for c in diff["conflicts"]], ["L3"])
            diff = stage("Tresor.md", "## §1 Notfallzugang\nNotfallzugang Administratorkonten Tresor DELTA wird nach 12 Stunden gesperrt.", "L2")
            self.assertEqual([c["kind"] for c in diff["conflicts"] if c.get("kind")], ["downgrade"])
            self.assertNotIn("GAMMA", seen_by_l2())  # the replaced text
            stage("Tresor.md", "## §1 Notfallzugang\nNotfallzugang Administratorkonten Tresor OMEGA wird nach 12 Stunden gesperrt.", "L3", approve=True)
            self.assertNotIn("GAMMA", seen_by_l2())  # the quote of a replaced document
            path = data / "pocket-ciso-db.json"
            db = json.loads(path.read_text(encoding="utf-8"))
            for d in db["staged_diffs"]:  # diffs written before the roles were stored
                for x in d["hunks"] + d["conflicts"]:
                    x.pop("oldMinRole", None)
                    if "quote" in x:
                        x.pop("minRole", None)
            path.write_text(json.dumps(db), encoding="utf-8")
            self.assertNotIn("GAMMA", seen_by_l2())
            self.assertIn("Konten.md", seen_by_l2())  # control: L2 still sees what it may read

    def test_logout_ends_the_session_and_the_audit_numbers_are_gapless(self) -> None:
        with self.gateway(ev.PASSWORDS) as (post, data):
            tok = [post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")]
            self.assertEqual(post({"action": "logout"}, tok[0])[0], 200)
            self.assertEqual(post({"action": "export_report"}, tok[0])[0], 403)
            self.assertTrue(post({"action": "export_report"}, tok[1])[1]["report"]["chain"]["valid"])  # the other session goes on
            path = data / "pocket-ciso-db.json"
            db = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn(tok[0], json.dumps(db))
            db["audit_logs"] = []
            del db["meta"]["auditAnchor"]
            path.write_text(json.dumps(db), encoding="utf-8")
            self.assertFalse(post({"action": "export_report"}, tok[1])[1]["report"]["chain"]["valid"])

    def test_new_password_ends_the_sessions_of_that_role(self) -> None:
        with tempfile.TemporaryDirectory() as keep:
            fixed = {"POCKET_CISO_DATA_DIR": keep}
            with self.gateway(ev.PASSWORDS, **fixed) as (post, _):
                tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}
            with self.gateway(ev.PASSWORDS, **fixed) as (post, _):  # an ordinary restart ends nothing
                self.assertEqual([post({"action": "export_report"}, tok[r])[0] for r in ("L2", "L3")], [200, 200])
            new = {**ev.PASSWORDS, "L3": "another-l3-password-xyz"}
            with self.gateway(new, **fixed) as (post, _):
                self.assertEqual([post({"action": "reject", "diffId": "x", "reason": "Test"}, tok["L3"])[0], post({"action": "export_report"}, tok["L2"])[0]], [403, 200])
                fresh = post({"action": "authenticate", "role": "L3", "password": new["L3"]})[1]["token"]
                self.assertEqual(post({"action": "reject", "diffId": "x", "reason": "Test"}, fresh)[0], 404)  # allowed again: only the diff is missing
            db = (Path(keep) / "pocket-ciso-db.json").read_text(encoding="utf-8")
            self.assertNotIn(new["L3"], db)

    def test_personal_accounts_replace_the_shared_password(self) -> None:
        import subprocess
        import sys
        from engine import store
        from engine.store import actor_for
        own = "Ännes eigenes Passwort"
        with tempfile.TemporaryDirectory() as keep:
            fixed = {"POCKET_CISO_DATA_DIR": keep}
            path = Path(keep) / "pocket-ciso-db.json"

            def cli(*args: str, code: int = 0, **env: str) -> str:
                r = subprocess.run([sys.executable, "-m", "engine.accounts", *args], cwd=ev.ROOT, env={**ev.base_env(Path(keep), "python"), **fixed, **env}, capture_output=True, text=True)
                self.assertEqual(r.returncode, code, r.stdout + r.stderr)
                return r.stdout + r.stderr

            def initial(*args: str) -> str:
                return cli(*args).split("gültig): ")[1].split()[0]

            def login(email: str, password: str, new: str = "") -> tuple[int, dict]:
                return post({"action": "authenticate", "role": "L3", "email": email, "password": password, "newPassword": new})

            def who(token: str) -> str:
                """The person behind a session; gateway and Python engine must agree."""
                engine = actor_for(json.loads(path.read_text(encoding="utf-8")), token)
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {token}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    s = json.loads(r.read())["session"]
                self.assertEqual((s["email"], s["role"]), (engine["email"], engine["role"]))
                return f"{s['email']} {s['role']}"

            nobody = "employee@company.at L1"
            with self.gateway(ev.PASSWORDS, **fixed) as (post, _):
                shared = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}
                first = initial("add", " Anna@Firma.at ", "L3")
                self.assertEqual((who(shared["L3"]), who(shared["L2"])), (nobody, "admin@company.at L2"))  # only that role changes over
                self.assertEqual(post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["code"], "PERSONAL_LOGIN_REQUIRED")
                self.assertEqual(login("anna@firma.at", first)[1]["code"], "PASSWORD_CHANGE_REQUIRED")
                self.assertEqual([login("anna@firma.at", first, n)[1]["code"] for n in ("short", first)], ["BAD_NEW_PASSWORD"] * 2)
                status, body = login("ANNA@firma.at", first, own)
                self.assertEqual((status, body["session"]["email"]), (200, "anna@firma.at"))
                anna = body["token"]
                self.assertEqual(who(anna), "anna@firma.at L3")
                self.assertEqual(post({"action": "reject", "diffId": "x", "reason": "Test"}, anna)[0], 404)  # allowed: only the diff is missing
                wrong = [login(e, p)[1] for e, p in (("anna@firma.at", first), ("nobody@firma.at", "my-secret-password"))]
                self.assertEqual(wrong[0], wrong[1])  # the answer does not tell which addresses exist
                self.assertEqual(login("anna@firma.at", own.replace("Ä", "A\u0308"))[0], 200)  # the same letter typed on another system

                self.assertIn("einzige", cli("role", "anna@firma.at", "L2", code=1))  # else the shared password of L3 would be back
                cli("add", "carl@firma.at", "L3")
                cli("role", "anna@firma.at", "L2")
                self.assertEqual((who(anna), who(shared["L2"])), (nobody, nobody))
                anna = login("anna@firma.at", own)[1]["token"]
                self.assertEqual(who(anna), "anna@firma.at L2")
                before = json.loads(path.read_text(encoding="utf-8"))
                cli("lock", "anna@firma.at")
                self.assertEqual((who(anna), login("anna@firma.at", own)[0]), (nobody, 401))
                self.assertIn("gesperrt", cli("list"))

                # the file is edited: an older entry put back, the list emptied, a role written in
                good = path.read_text(encoding="utf-8")
                for accounts in (before["accounts"], [], None, [{**before["accounts"][0], "role": "L3"}, before["accounts"][1]]):
                    db = {**json.loads(good), "accounts": accounts}
                    if accounts is None:
                        del db["accounts"]
                    path.write_text(json.dumps(db), encoding="utf-8")
                    self.assertEqual((who(anna), who(shared["L2"]), who(shared["L3"])), (nobody,) * 3)
                    self.assertEqual([login("anna@firma.at", own)[0], post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[0]], [503, 503])
                    self.assertIn("Audit-Log", cli("unlock", "anna@firma.at", code=1))
                for entry in ({"detail": "Rolle L2, aktiv; Konten " + store.accounts_hash(before)}, {"action": "NOTE"}):
                    db = {**json.loads(good), "accounts": before["accounts"]}  # an older entry put back and the audit log edited to match
                    next(e for e in db["audit_logs"] if e["action"] == "ACCOUNT_LOCK").update(entry)
                    path.write_text(json.dumps(db), encoding="utf-8")
                    self.assertEqual((who(anna), login("anna@firma.at", own)[0]), (nobody, 503))
                    self.assertIn("ACHTUNG", cli("list"))
                    cli("role", "anna@firma.at", "L3", code=1)
                path.write_text(good, encoding="utf-8")
                self.assertIn("SECRET", cli("unlock", "anna@firma.at", code=1, POCKET_CISO_SECRET="x" * 40))

                cli("unlock", "anna@firma.at")
                self.assertEqual(who(anna), nobody)  # a session from before the lock stays ended
                anna = login("anna@firma.at", own)[1]["token"]
                again = initial("reset", "anna@firma.at")
                self.assertEqual((who(anna), login("anna@firma.at", own)[0]), (nobody, 401))
                anna = login("anna@firma.at", again, own + "2")[1]["token"]
                post({"action": "logout"}, anna)
                self.assertEqual(who(anna), nobody)
                late = initial("add", "ben@firma.at", "L3")
                db = json.loads(path.read_text(encoding="utf-8"))
                ben = db["accounts"][-1]
                ben["initialUntil"] = 1  # the initial password has run out
                ben["sig"] = store.account_signature(ben)
                store.append_audit(db, "test", "SYSTEM", "ACCOUNT_TEST", "ben@firma.at", "SUCCESS", f"Konten {store.accounts_hash(db)}")
                path.write_text(json.dumps(db), encoding="utf-8")
                for role in ("L2", "L3"):  # another command does not extend it
                    cli("role", "ben@firma.at", role)
                    self.assertEqual(login("ben@firma.at", late)[1]["code"], "INVALID_CREDENTIALS")
                self.assertEqual(login("ben@firma.at", initial("reset", "ben@firma.at"))[1]["code"], "PASSWORD_CHANGE_REQUIRED")
                report = post({"action": "export_report"}, login("anna@firma.at", own + "2")[1]["token"])[1]["report"]
                self.assertTrue(report["chain"]["valid"])
            with self.gateway({"L2": "", "L3": ""}, **fixed) as (post, _):  # the shared passwords can leave the .env
                self.assertEqual(login("anna@firma.at", own + "2")[0], 200)
            text = path.read_text(encoding="utf-8")
            for secret in (first, again, own, "my-secret-password"):
                self.assertNotIn(secret, text)
            self.assertNotIn("nobody@firma.at", text)

    def test_one_command_starts_and_stops_both(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            front, behind = ev.free_port(), ev.free_port()
            env = {**ev.base_env(Path(tmp), "python"), "PORT": str(front), "ENGINE_PORT": str(behind), "POCKET_CISO_ENV_FILE": "/dev/null"}
            start = lambda: subprocess.Popen(["sh", str(ev.ROOT / "scripts/serve.sh")], cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)  # noqa: E731
            p = start()
            self.assertIn("Pocket CISO läuft auf", next(line for line in p.stdout if "Pocket CISO" in line or "nicht bereit" in line))
            with urllib.request.urlopen(f"http://127.0.0.1:{front}/api/v1") as r:
                self.assertEqual(json.load(r)["backend"]["mode"], "python")
            with urllib.request.urlopen(f"http://127.0.0.1:{front}/") as r:  # in the page itself, before any script runs
                self.assertIn("Testversion mit KI.", r.read().decode())
            second = start()
            self.assertIn(f"Port {front} und {behind}", second.communicate(timeout=30)[0])
            self.assertEqual(second.returncode, 1)
            p.terminate()
            p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0)
            for port in (front, behind):
                with socket.socket() as s:
                    self.assertNotEqual(s.connect_ex(("127.0.0.1", port)), 0)

    def test_without_the_engine_documents_are_read_only(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True, POCKET_CISO_DATA_DIR=(keep := tempfile.mkdtemp())) as (post, _):
            l3 = post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["token"]
            stage = {"action": "stage_policy", "title": "Test", "targetDoc": "Tresor.md", "newText": "Der Tresor wird täglich geprüft.", "minRole": "L1"}
            diff = post(stage, l3)[1]["diff"]["id"]
            self.assertEqual(post({"action": "approve", "diffId": diff}, l3)[0], 200)
            waiting = post({**stage, "targetDoc": "Garage.md", "newText": "Die Garage schließt am Abend."}, l3)[1]["diff"]["id"]
        with self.gateway(ev.PASSWORDS, POCKET_CISO_DATA_DIR=keep) as (post, _):
            before = (Path(keep) / "pocket-ciso-db.json").read_bytes()
            for payload in ({**stage, "newText": "Der Tresor bleibt offen."}, {"action": "sync_inbox"}, {"action": "approve", "diffId": waiting}, {"action": "decide_replacement", "diffId": waiting}):
                status, body = post(payload, l3)
                self.assertEqual((status, body["code"]), (503, "ENGINE_OFFLINE"))
            self.assertEqual((Path(keep) / "pocket-ciso-db.json").read_bytes(), before)
            self.assertIn("täglich", json.dumps(post({"action": "query", "question": "Wird der Tresor geprüft?"})[1], ensure_ascii=False))
            self.assertEqual(post({"action": "reject", "diffId": waiting, "reason": "Nicht nötig"}, l3)[0], 200)  # nothing goes live
            self.assertEqual(post({"action": "withdraw", "docName": "Tresor.md", "reason": "Ersatzlos gestrichen"}, l3)[0], 200)
        shutil.rmtree(keep)

    def test_live_texts_are_compared_with_the_audit_log(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            l3 = post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["token"]
            valid = lambda: post({"action": "export_report"}, l3)[1]["report"]["chain"]["valid"]
            path = data / "pocket-ciso-db.json"

            def approve(doc: str, text: str) -> None:
                diff = post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": text, "minRole": "L2"}, l3)[1]["diff"]
                self.assertEqual(post({"action": "approve", "diffId": diff["id"]}, l3)[0], 200)

            def edit(change) -> None:
                db = json.loads(path.read_text(encoding="utf-8"))
                change(db)
                path.write_text(json.dumps(db, ensure_ascii=False), encoding="utf-8")

            self.assertTrue(valid())
            approve("Besucher.md", "Besucher „melden“ sich\tam Empfang an – immer.")
            self.assertTrue(valid())

            def as_before_the_check(db: dict) -> None:  # an older database: the chain is intact but records no texts
                for e in db["audit_logs"]:
                    e["detail"] = e["detail"].split("Bestand ")[0]
                db["audit_logs"], old, db["meta"]["nextAudit"] = [], db["audit_logs"], 1
                db["meta"].pop("auditAnchor")
                for e in old:
                    if e["action"] != "LIVE_BASELINE":
                        helpers.rag.append_audit(db, e["actor"], e["role"], e["action"], e["target"], e["status"], e["detail"])
            with unittest.mock.patch("engine.store.auth_secret", return_value=ev.SECRET):
                edit(as_before_the_check)
            self.assertTrue(valid())  # recorded once at the first start
            db = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual([e["action"] for e in db["audit_logs"]].count("LIVE_BASELINE"), 1)
            self.assertEqual(helpers.rag.store.recorded_live_hash(db), helpers.rag.store.live_hash(db["live_chunks"]))  # Python and Node hash alike

            edit(lambda db: db["live_chunks"][0].update(minRole="L1"))
            self.assertFalse(valid())
            approve("Garage.md", "Die Garage schließt am Abend.")
            self.assertFalse(valid())  # a later approval does not cover it up
            edit(lambda db: db["live_chunks"][0].update(minRole="L2"))
            self.assertFalse(valid())  # the approval above went unrecorded; a backup restores a valid state

    def test_tickets_export_and_inbox_follow_the_reading_role(self) -> None:
        """New inbox documents wait for the CISO; export and tickets list what the role may read."""
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}

            def seen(role: str) -> dict:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok[role]}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())

            def stage(doc: str, text: str, role: str) -> dict:
                return post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": text, "minRole": role}, tok["L3"])[1]["diff"]

            (data.parent / "inbox").mkdir(exist_ok=True)
            (data.parent / "inbox" / "Gehaltsband.md").write_text("## §1 Stufen\nDas Gehaltsband GAMMA gilt ab Januar.\n", encoding="utf-8")
            self.assertEqual(len(post({"action": "sync_inbox"}, tok["L2"])[1]["report"]["staged"]), 1)
            self.assertNotIn("GAMMA", json.dumps(seen("L2")))
            waiting = next(d for d in seen("L3")["diffs"] if d["docName"] == "Gehaltsband.md")
            self.assertEqual(post({"action": "approve", "diffId": waiting["id"]}, tok["L3"])[0], 200)
            self.assertIn("GAMMA", json.dumps(seen("L2")))  # decided: readable from L2 on

            first = stage("Tresor.md", "## §1 Notfallzugang DELTA\nNotfallzugang Administratorkonten Tresor wird nach 12 Stunden gesperrt.", "L3")
            self.assertEqual(post({"action": "approve", "diffId": first["id"]}, tok["L3"])[0], 200)
            diff = stage("Konten.md", "## §1 Sperre\nNotfallzugang Administratorkonten Tresor wird nach 48 Stunden gesperrt.", "L2")
            ticket = post({"action": "create_sync_ticket", "diffId": diff["id"], "conflictId": diff["conflicts"][0]["id"]}, tok["L3"])[1]["ticket"]
            solve = {"action": "resolve_ticket", "ticketId": ticket["id"], "resolutionNote": "erledigt"}
            self.assertEqual(post(solve, tok["L2"])[0], 404)
            report = post({"action": "export_report"}, tok["L2"])[1]["report"]
            self.assertEqual((report["tickets"], [p["docName"] for p in report["activePolicies"]], report["omittedPolicies"]), ([], ["Gehaltsband.md"], 1))
            self.assertNotIn("§1 Notfallzugang DELTA", json.dumps(report, ensure_ascii=False))
            report = post({"action": "export_report"}, tok["L3"])[1]["report"]
            self.assertEqual((len(report["tickets"]), len(report["activePolicies"]), "omittedPolicies" in report), (1, 2, False))
            self.assertEqual(post(solve, tok["L3"])[0], 200)

            asked = [post({"action": "query", "question": q})[1]["result"] for q in ("Notfallzugang Administratorkonten Tresor", "Papageien Kaugummi Fahrrad")]
            self.assertEqual(*[(r["kind"], r["segments"], sorted(r["trace"]), r["trace"]["topScore"], r["trace"]["confidence"]) for r in asked])

    def test_a_reported_answer_names_its_sources_only_to_who_may_read_them(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}
            for doc, role, text in (("Kantine.md", "L1", "Suppe gibt es ab elf Uhr."), ("Tresor.md", "L3", "Der Code liegt beim Vorstand.")):
                diff = post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": f"## §1 {doc[:3]}\n{text}", "minRole": role}, tok["L3"])[1]["diff"]
                self.assertEqual(post({"action": "approve", "diffId": diff["id"]}, tok["L3"])[0], 200)
            ids = {c["docName"]: c["id"] for c in json.loads((data / "pocket-ciso-db.json").read_text(encoding="utf-8"))["live_chunks"]}
            report = lambda q, tk=None: post({"action": "create_ticket", "question": q, "reason": "WRONG_ANSWER", "sources": [*ids.values(), "x", 5]}, tk)[1]["ticket"]  # noqa: E731
            anyone, ciso = report("Wann ist offen?"), report("Wann ist der Tresor offen?", tok["L3"])
            self.assertIn("Kantine.md §1 Kan", anyone["description"])
            self.assertNotIn("Tresor.md", anyone["description"])  # an id that was guessed names nothing
            self.assertIn("Tresor.md", ciso["description"])
            self.assertEqual(report("Wann ist offen?")["id"], anyone["id"])
            self.assertNotEqual(post({"action": "create_ticket", "question": "Wann ist offen?", "reason": "LOW_CONFIDENCE", "sources": "x"})[1]["ticket"]["id"], anyone["id"])
            tickets = {r: [t["id"] for t in post({"action": "export_report"}, tok[r])[1]["report"]["tickets"]] for r in tok}
            self.assertIn(anyone["id"], tickets["L2"])
            self.assertNotIn(ciso["id"], tickets["L2"])
            self.assertIn(ciso["id"], tickets["L3"])

    @contextmanager
    def with_answers(self):
        """Gateway with documents for each role; yields post, the data dir, tokens, live(doc) and approve(...) for an approved answer."""
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {"L1": None, **{r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}}
            path = data / "pocket-ciso-db.json"

            def release(doc: str, role: str, text: str) -> None:
                diff = post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": text, "minRole": role}, tok["L3"])[1]["diff"]
                status, body = post({"action": "approve", "diffId": diff["id"]}, tok["L3"])
                self.assertEqual(status, 200, body)

            def live(doc: str) -> dict:
                return next(c for c in json.loads(path.read_text(encoding="utf-8"))["live_chunks"] if c["docName"].startswith(doc))  # an update of "Kantine" is named Kantine_v2

            def approve(question: str, answer: str, doc: str, role: str = "L1", token: str | None = tok["L3"], **more) -> tuple[int, dict]:
                c = live(doc)
                return post({"action": "approve_answer", "questions": [question], "answer": answer, "minRole": role, "sources": [{"id": c["id"], "sha256": c["sha256"]}], **more}, token)

            release("Kantine.md", "L1", "## §1 Zeiten\nSuppe gibt es ab elf Uhr.\n\n## §2 Ort\nDie Kantine liegt im Erdgeschoss.")
            release("Tresor.md", "L3", "## §1 Code\nDer Code liegt beim Vorstand.")
            yield post, path, tok, release, approve

    def test_an_approved_answer_is_given_for_exactly_its_question_and_role(self) -> None:
        with self.with_answers() as (post, path, tok, _, approve):
            ask = lambda q, r="L1": post({"action": "query", "question": q}, tok[r])[1]["result"]  # noqa: E731
            answer = "Ja, täglich.\nAusnahme: Feiertage."
            self.assertEqual([approve("Gibt es Suppe?", answer, "Kantine", token=tok[r])[0] for r in ("L1", "L2")], [403, 403])
            status, body = approve("Gibt es Suppe?", answer, "Kantine")
            self.assertEqual((status, body.get("id")), (200, "ANT-0001"))
            for q in ("Gibt es Suppe?", "  gibt es\u00a0SUPPE ", "Gibt es Sup\u00adpe?!"):
                got = ask(q)
                self.assertEqual((got["kind"], got["segments"][0]["text"], got["approved"].get("by")), ("answer", answer, None), q)
                self.assertEqual([c["docName"] for c in got["citations"].values()], ["Kantine.md"])
                self.assertIsNone(post({"action": "query_fast", "question": q})[1]["fast"])
            def snapshot(token: str | None) -> dict:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {token}"} if token else {})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())

            # the account that approved is for L2 and L3: in the document list, search hits, answers and approved answers
            time.sleep(1.1)  # the gateway may still remember that the engine was not up yet
            self.assertEqual(post({"action": "health"})[1]["backend"]["mode"], "python")
            for r, named in (("L1", False), ("L2", True)):
                for sent in (snapshot(tok[r])["chunks"], ask("Gibt es Suppe?", r), ask("Wo liegt die Kantine?", r), post({"action": "query_fast", "question": "Wo liegt die Kantine?"}, tok[r])[1]["fast"]):
                    self.assertIn("Kantine", json.dumps(sent))
                    self.assertEqual("ciso@company.at" in json.dumps(sent), named, (r, sent))
            for q in ("Gibt es keine Suppe?", "Gibt es Suppe am Sonntag?", "Suppe", "Gibt es Suppe? Und Brot?", "Gibt es Suppe²?"):
                self.assertNotIn("approved", ask(q), q)

            # nobody below its role learns of an answer: not the text, not the question, not that there is one
            self.assertEqual(approve("Wo liegt der Tresorcode?", "Beim Vorstand, Raum GAMMA.", "Tresor.md")[1]["code"], "ROLE_TOO_LOW")
            before = {r: ask("Wo liegt der Tresorcode?", r) for r in ("L1", "L2")}
            self.assertEqual(approve("Wo liegt der Tresorcode?", "Beim Vorstand, Raum GAMMA.", "Tresor.md", "L3")[0], 200)
            self.assertEqual(approve("Wer kocht?", "Die Köchin DELTA.", "Kantine", "L2")[0], 200)  # a role above that of its source
            for r in ("L1", "L2"):
                after = ask("Wo liegt der Tresorcode?", r)
                self.assertEqual([after[k] for k in ("kind", "segments")], [before[r][k] for k in ("kind", "segments")])
            self.assertIn("approved", ask("Wo liegt der Tresorcode?", "L3"))
            self.assertEqual(["approved" in ask("Wer kocht?", r) for r in tok], [False, True, True])

            def snap(role: str) -> dict:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok[role]}"} if tok[role] else {})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())
            shown = {r: snap(r) for r in tok}
            self.assertEqual([len(shown[r]["answeredQuestions"]) for r in tok], [1, 2, 3])
            self.assertEqual([shown[r]["approvedAnswers"] is None for r in tok], [True, True, False])
            self.assertEqual([a["state"] for a in shown["L3"]["approvedAnswers"]], ["valid"] * 3)
            self.assertFalse({"seal", "base"} & set(shown["L3"]["approvedAnswers"][0]))
            for hidden in ("GAMMA", "Tresorcode"):
                self.assertNotIn(hidden, json.dumps([shown["L1"], shown["L2"], post({"action": "export_report"}, tok["L2"])[1]], ensure_ascii=False))
            self.assertNotIn("DELTA", json.dumps(shown["L1"], ensure_ascii=False))

            # wrong input changes nothing
            before_text = path.read_text(encoding="utf-8")
            for code, args, more in (("QUESTION_TAKEN", ("gibt es suppe", "Nein.", "Kantine"), {}), ("BAD_QUESTION", ("?!", "Nein.", "Kantine"), {}), ("BAD_ANSWER", ("Neu?!", " ", "Kantine"), {}),
                                     ("BAD_ANSWER", ("Neue Frage", "x" * 2001, "Kantine"), {}), ("BAD_ROLE", ("Neue Frage", "Nein.", "Kantine", "toString"), {}), ("NO_SOURCE", ("Neue Frage", "Nein.", "Kantine"), {"sources": []}),
                                     ("SOURCE_CHANGED", ("Neue Frage", "Nein.", "Kantine"), {"sources": [{"id": "x", "sha256": "x"}]}), ("SOURCE_CHANGED", ("Neue Frage", "Nein.", "Kantine"), {"sources": [None]}),
                                     ("ANSWER_ENDED", ("Neue Frage", "Nein.", "Kantine"), {"replaces": "ANT-9999"}), ("ALREADY_RESOLVED", ("Neue Frage", "Nein.", "Kantine"), {"ticketId": "CISO-1"})):
                self.assertEqual(approve(*args, **more)[1]["code"], code)
            self.assertEqual(path.read_text(encoding="utf-8"), before_text)

    def test_an_approved_answer_ends_with_its_source(self) -> None:
        with self.with_answers() as (post, path, tok, release, approve):
            approved = lambda q="Gibt es Suppe?": post({"action": "query", "question": q})[1]["result"].get("approved") is not None  # noqa: E731
            chain = lambda: post({"action": "export_report"}, tok["L3"])[1]["report"]["chain"]["valid"]  # noqa: E731
            asked = post({"action": "create_ticket", "question": "Gibt es Suppe?", "reason": "LOW_CONFIDENCE"})[1]
            mine = lambda: post({"action": "ticket_replies", "receipts": [asked["receipt"]]})[1]["replies"][0]  # noqa: E731
            self.assertEqual(approve("Gibt es Suppe?", "Ja.", "Kantine", ticketId=asked["ticket"]["id"])[0], 200)
            self.assertEqual((mine()["status"], mine()["reply"], mine()["ask"], approved()), ("resolved", None, "Gibt es Suppe?", True))

            release("Garage.md", "L1", "## §1 Garage\nDie Garage schließt am Abend.")
            self.assertTrue(approved())  # another document
            release("Kantine.md", "L1", "## §2 Ort\nDie Kantine liegt im Keller.")  # not the section that is cited
            self.assertFalse(approved())
            self.assertNotIn("ask", mine())
            self.assertTrue(chain())
            self.assertEqual(approve("Gibt es Suppe?", "Ja, im Keller.", "Kantine")[1]["code"], "QUESTION_TAKEN")  # the old one is to be renewed
            self.assertEqual(approve("Gibt es heute Suppe?", "Ja, im Keller.", "Kantine", replaces="ANT-0001")[1]["id"], "ANT-0002")
            self.assertEqual((approved(), approved("Gibt es heute Suppe?"), mine()["ask"]), (False, True, "Gibt es heute Suppe?"))

            good = path.read_text(encoding="utf-8")

            def edited(change) -> tuple[bool, bool]:
                db = json.loads(good)
                change(db["approved_answers"])
                path.write_text(json.dumps(db, ensure_ascii=False), encoding="utf-8")
                return approved("Gibt es heute Suppe?") or approved(), chain()
            self.assertEqual(edited(lambda a: None), (True, True))  # control
            self.assertEqual(edited(lambda a: a[1].update(answer="Nein.")), (False, False))  # someone with access to the file
            self.assertEqual(edited(lambda a: a[1].update(minRole="L2")), (False, False))
            self.assertEqual(edited(lambda a: a.pop()), (False, False))
            self.assertEqual(edited(lambda a: a[0].pop("endedAt")), (True, False))
            path.write_text(good, encoding="utf-8")

            self.assertEqual(post({"action": "end_answer", "id": "ANT-0002", "reason": "Veraltet"}, tok["L2"])[0], 403)
            self.assertEqual(post({"action": "end_answer", "id": "ANT-0002", "reason": "Veraltet"}, tok["L3"])[0], 200)
            self.assertEqual((approved("Gibt es heute Suppe?"), chain()), (False, True))

            self.assertEqual(approve("Gibt es Suppe?", "Ja.", "Kantine")[0], 200)
            self.assertTrue(approved())
            self.assertEqual(post({"action": "withdraw", "docName": next(iter(post({"action": "query", "question": "Gibt es Suppe?"})[1]["result"]["citations"].values()))["docName"], "reason": "Kantine geschlossen"}, tok["L3"])[0], 200)
            self.assertFalse(approved())

    def test_a_waiting_document_names_the_approved_answers_it_may_contradict(self) -> None:
        with self.with_answers() as (post, path, tok, release, approve):
            def touched(role: str = "L3") -> dict:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok[role]}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return {d["docName"]: d.get("touchedAnswers") for d in json.loads(r.read())["diffs"]}

            def stage(doc: str, text: str) -> dict:
                return post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": text, "minRole": "L1"}, tok["L3"])[1]["diff"]

            self.assertEqual(approve("Ab wann gibt es Suppe?", "Ab elf Uhr.", "Kantine")[0], 200)
            self.assertEqual(approve("Wo liegt der Tresorcode?", "Beim Vorstand.", "Tresor", "L3")[0], 200)
            menu = stage("Speiseplan.md", "## §1 Wochenende\nAm Samstag ist geschlossen.\n\n## §2 Suppe\nSuppe wird erst am Nachmittag ausgegeben.")
            stage("Garage.md", "## §1 Garage\nDie Garage schließt am Abend.")
            update = stage("Kantine.md", "## §1 Zeiten\nSuppe gibt es ab zwölf Uhr.")
            self.assertEqual(update["replacesDoc"] is not None, True)
            hit = [{"id": "ANT-0001", "hunkIds": [next(h["id"] for h in menu["hunks"] if "Suppe" in h["section"])]}]
            self.assertEqual(touched(), {menu["docName"]: hit, "Garage.md": [], update["docName"]: []})  # the update ends the answer anyway
            self.assertEqual(set(touched("L2").values()), {None})

            # a conflict with the cited section counts without a word in common
            db = json.loads(path.read_text(encoding="utf-8"))
            garage = next(d for d in db["staged_diffs"] if d["docName"] == "Garage.md")
            source = next(c for c in db["live_chunks"] if c["docName"] == "Tresor.md")
            garage["conflicts"] = [{"id": "c1", "chunkId": source["id"], "docName": "Tresor.md", "section": source["section"], "quote": "", "message": "", "similarity": 1, "severity": "high", "status": "open", "ticketId": None}]
            path.write_text(json.dumps(db, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(touched()["Garage.md"], [{"id": "ANT-0002", "hunkIds": []}])

            self.assertEqual(post({"action": "approve", "diffId": menu["id"]}, tok["L3"])[0], 200)
            self.assertIn("approved", post({"action": "query", "question": "Ab wann gibt es Suppe?"})[1]["result"])  # only L3 ends it
            self.assertEqual(post({"action": "end_answer", "id": "ANT-0001", "reason": "Neue Zeiten"}, tok["L3"])[0], 200)
            self.assertEqual(touched()[update["docName"]], [])

    def test_who_asked_reads_the_reply_but_not_the_note(self) -> None:
        with self.gateway(ev.PASSWORDS) as (post, _):
            l2 = post({"action": "authenticate", "role": "L2", "password": ev.PASSWORDS["L2"]})[1]["token"]
            ask = lambda q: post({"action": "create_ticket", "question": q, "reason": "LOW_CONFIDENCE"})[1]  # noqa: E731
            seen = lambda *r: post({"action": "ticket_replies", "receipts": r})[1]["replies"]  # noqa: E731
            first, again, other = ask("Gilt das im Lager?"), ask("Gilt das im Lager?"), ask("Und im Zug?")
            self.assertEqual(first["ticket"]["id"], again["ticket"]["id"])
            self.assertEqual([(t["status"], t["reply"]) for t in seen(first["receipt"])], [("open", None)])
            self.assertEqual(post({"action": "resolve_ticket", "ticketId": first["ticket"]["id"], "resolutionNote": "Intern: Lücke in Kapitel 3", "reply": "Ja, seit heute."}, l2)[0], 200)
            for own in (first["receipt"], again["receipt"]):
                self.assertEqual(seen(own), [{"receipts": [own], "id": first["ticket"]["id"], "title": first["ticket"]["title"], "status": "resolved", "reply": "Ja, seit heute."}])
            self.assertEqual(seen(first["ticket"]["id"], *again["ticket"]["receipts"], 5, None), [])  # neither the number nor the stored hash opens it
            self.assertEqual(seen(other["receipt"])[0]["reply"], None)
            self.assertEqual(post({"action": "ticket_replies", "receipts": "x"})[1]["replies"], [])
            signed_in = post({"action": "create_ticket", "question": "Wer hat den Tresorcode?", "reason": "LOW_CONFIDENCE"}, l2)[1]
            self.assertEqual((signed_in.get("receipt"), "receipts" in signed_in["ticket"]), (None, False))  # else it is readable in this browser after logging out

    def test_a_version_that_only_drops_sections_counts_as_reviewed(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            l3 = post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["token"]
            inbox = data.parent / "inbox"
            inbox.mkdir(exist_ok=True)
            stay = "## §1 Zweck\nDiese Ordnung gilt im gesamten Betrieb.\n"
            for text in (stay + "## §2 Hunde\nHunde sind im Lager verboten.\n", stay):
                (inbox / "Ordnung.md").write_text(text, encoding="utf-8")
                [draft] = post({"action": "sync_inbox"}, l3)[1]["report"]["staged"]
                self.assertEqual(post({"action": "approve", "diffId": draft["diffId"]}, l3)[0], 200)
            req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {l3}"})
            with urllib.request.urlopen(req, timeout=30) as r:
                snap = json.loads(r.read())
            [chunk] = snap["chunks"]
            self.assertGreater(snap["lastReviews"]["Ordnung.md"], chunk["updatedAt"])

    def test_documents_imported_together_are_checked_at_approval_and_get_their_role(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            inbox = data.parent / "inbox"
            inbox.mkdir(exist_ok=True)
            (inbox / "A_Kennwortregel.md").write_text("## §1 Länge\nPasswörter müssen mindestens 15 Zeichen lang sein.\n", encoding="utf-8")
            (inbox / "B_Endgeraete.md").write_text("## §4 Konten\nPasswörter müssen mindestens 12 Zeichen lang sein.\n", encoding="utf-8")
            l3 = post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["token"]
            a, b = (x["diffId"] for x in post({"action": "sync_inbox"}, l3)[1]["report"]["staged"])
            self.assertEqual(post({"action": "approve", "diffId": a, "minRole": "L1"}, l3)[0], 200)
            retry = {"action": "approve", "diffId": b, "override": True, "overrideReason": "Gilt bis zur Überarbeitung"}
            self.assertEqual(post(retry, l3)[1].get("code"), "CONFLICTS_ADDED")
            self.assertEqual(post(retry, l3)[0], 200)
            db = json.loads((data / "pocket-ciso-db.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(c["minRole"] for c in db["live_chunks"]), ["L1", "L2"])
            l3_doc = {"action": "stage_policy", "title": "Vorstandsregel", "targetDoc": "Vorstandsregel_v1.md", "newText": "## §1 Tresor\nDer Tresor wird täglich geprüft.", "minRole": "L3"}
            self.assertEqual(post({"action": "approve", "diffId": post(l3_doc, l3)[1]["diff"]["id"]}, l3)[0], 200)
            (inbox / "Vorstandsregel_v2.md").write_text("## §1 Tresor\nDer Tresor wird wöchentlich geprüft.\n", encoding="utf-8")
            post({"action": "sync_inbox"}, l3)
            db = json.loads((data / "pocket-ciso-db.json").read_text(encoding="utf-8"))
            self.assertEqual([(d["replacesDoc"], d["hunks"][0]["minRole"]) for d in db["staged_diffs"]], [(None, "L3")])  # the role follows the name at once, the replacement is for L3 to decide
            self.assertEqual(post({"action": "approve", "diffId": db["staged_diffs"][0]["id"], "override": True, "overrideReason": "Gilt bis zur Überarbeitung"}, l3)[1]["code"], "REPLACEMENT_UNDECIDED")

    def test_lost_or_damaged_database_is_not_replaced_by_an_empty_one(self) -> None:
        with self.gateway(ev.PASSWORDS) as (post, data):
            path = data / "pocket-ciso-db.json"
            question = {"action": "query", "question": "Wie lang muss ein Passwort sein?"}
            path.write_text('{"meta":', encoding="utf-8")
            self.assertEqual([post(question)[i] if i == 0 else post(question)[1]["code"] for i in (0, 1)], [503, "DB_CORRUPT"])
            self.assertEqual(path.read_text(encoding="utf-8"), '{"meta":')
            path.unlink()
            self.assertEqual(post(question)[1]["code"], "DB_MISSING")
            self.assertFalse(path.exists())

    def test_old_versions_and_withdrawal(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}

            def release(text: str, role: str) -> None:
                diff = post({"action": "stage_policy", "title": "Test", "targetDoc": "Tresor.md", "newText": text, "minRole": role}, tok["L3"])[1]["diff"]
                self.assertEqual(post({"action": "approve", "diffId": diff["id"], "override": True, "overrideReason": "Fassung freigegeben"}, tok["L3"])[0], 200)

            def everything_shown(token: str | None) -> str:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {token}"} if token else {})
                with urllib.request.urlopen(req, timeout=30) as r:
                    shown = [r.read().decode()]
                question = {"action": "query", "question": "Nach wie vielen Stunden wird der Tresorzugang GAMMA gesperrt?"}
                shown += [json.dumps(post(p, token)[1], ensure_ascii=False) for p in (question, {"action": "export_report"}, {"action": "history"})]
                return "".join(shown)

            release("## §1 Zugang\nDer Tresorzugang GAMMA wird nach 12 Stunden gesperrt.", "L1")
            self.assertIn("GAMMA wird nach 12", everything_shown(None))  # control: a text in force is found
            release("## §1 Zugang\nDer Tresorzugang OMEGA wird nach 48 Stunden gesperrt.", "L3")
            for t in (None, tok["L2"]):  # raised to L3: the old version is out of reach too
                self.assertNotIn("wird nach 12", everything_shown(t))
                self.assertEqual(post({"action": "history"}, t)[0], 403)
            [old] = post({"action": "history"}, tok["L3"])[1]["versions"]
            self.assertEqual((old["intact"], old["cause"], old["docName"], "chunks" in old), (True, "replaced", "Tresor.md", False))
            self.assertEqual(post({"action": "history", "id": old["id"]}, tok["L2"])[0], 403)
            [full] = post({"action": "history", "id": old["id"]}, tok["L3"])[1]["versions"]
            self.assertEqual([(c["minRole"], c["content"]) for c in full["chunks"]], [("L1", "Der Tresorzugang GAMMA wird nach 12 Stunden gesperrt.")])
            self.assertEqual(post({"action": "history", "id": "../pocket-ciso-db"}, tok["L3"])[0], 404)

            name = full["replacedBy"]
            def snapshot(token: str | None) -> dict:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {token}"} if token else {})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())
            before = snapshot(tok["L3"])
            released, written = before["lastReviews"][name], before["chunks"][0]["updatedAt"]
            self.assertGreaterEqual(released, written)  # the time of the approval entry, milliseconds after the text
            self.assertEqual([post({"action": "review", "docName": n}, t)[0] for n, t in ((name, None), (name, tok["L2"]), ("Fehlt.md", tok["L3"]), (name, tok["L3"]))], [403, 403, 404, 200])
            after = snapshot(tok["L3"])
            self.assertGreater(after["lastReviews"][name], released)
            self.assertEqual((after["integrity"]["valid"], after["chunks"][0]["updatedAt"]), (True, written))  # confirmed, not released again
            self.assertEqual((snapshot(tok["L2"])["lastReviews"], snapshot(None)["lastReviews"]), ({}, None))  # an L3 document is not named

            reason = "Ersatzlos gestrichen; alte Fassung " + "0" * 64  # free text that looks like a record
            self.assertEqual(post({"action": "withdraw", "docName": name, "reason": reason}, tok["L2"])[0], 403)
            self.assertEqual(post({"action": "withdraw", "docName": name, "reason": "kurz"}, tok["L3"])[1]["code"], "BAD_REASON")
            self.assertEqual(post({"action": "withdraw", "docName": name, "reason": reason}, tok["L3"])[1].get("withdrawn"), 1)
            self.assertEqual(post({"action": "withdraw", "docName": name, "reason": reason}, tok["L3"])[0], 404)
            for t in (None, *tok.values()):
                self.assertNotIn("wird nach 48", everything_shown(t))
            versions = post({"action": "history"}, tok["L3"])[1]["versions"]
            self.assertEqual([(v["cause"], v["intact"]) for v in versions], [("withdrawn", True), ("replaced", True)])

            def check() -> str:  # the Python side reads the same records
                env = {**os.environ, "POCKET_CISO_DATA_DIR": str(data), "POCKET_CISO_SECRET": ev.base_env(data.parent, "node")["POCKET_CISO_SECRET"]}
                return subprocess.run([sys.executable, str(ev.ROOT / "eval" / "restore_check.py")], env=env, capture_output=True, text=True).stdout
            self.assertIn("BESTANDEN", check())
            self.assertNotIn("NICHT", check())
            file = data / "history" / f"{old['id']}.json"
            file.write_text(file.read_text(encoding="utf-8").replace("12 Stunden", "24 Stunden"), encoding="utf-8")
            self.assertEqual([v["intact"] for v in post({"action": "history"}, tok["L3"])[1]["versions"]], [True, False])
            self.assertIn("wurde verändert", check())

    def test_draft_of_a_withdrawn_document_is_stale(self) -> None:
        """It adds one section and names the unchanged one nowhere: approved alone it would be a fragment (engine: test_history.py)."""
        with self.gateway(ev.PASSWORDS, engine=True) as (post, _):
            tok = post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["token"]
            v1 = "## §1 Zugang\nDer Tresor wird jeden Abend verschlossen."

            def stage(name: str, text: str) -> str:
                return post({"action": "stage_policy", "title": "Test", "targetDoc": name, "newText": text, "minRole": "L3"}, tok)[1]["diff"]["id"]

            def approve(diff: str) -> tuple:
                return post({"action": "approve", "diffId": diff, "override": True, "overrideReason": "für den Test freigegeben"}, tok)
            self.assertEqual(approve(stage("Tresor_v1.md", v1))[0], 200)
            diff = stage("Tresor_v2.md", v1 + "\n\n## §2 Schlüssel\nSchlüssel liegen beim Empfang.")
            self.assertEqual(post({"action": "decide_replacement", "diffId": diff, "replaces": "Tresor_v1.md"}, tok)[0], 200)
            self.assertEqual(post({"action": "withdraw", "docName": "Tresor_v1.md", "reason": "Ersatzlos gestrichen"}, tok)[0], 200)
            self.assertEqual(approve(diff)[1]["code"], "STALE_DIFF")

    def test_old_text_in_waiting_and_rejected_diffs_is_for_l3(self) -> None:
        """A diff and a conflict quote the text of their time; once that text is out of force (here: raised to L3), only L3 reads it."""
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}

            def stage(doc: str, text: str, role: str, who: str = "L3") -> str:
                return post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": f"## §1 Zugang\n{text}", "minRole": role}, tok[who])[1]["diff"]["id"]

            def seen(who: str) -> str:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok[who]}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.dumps(json.loads(r.read())["diffs"], ensure_ascii=False)
            approve = lambda i: post({"action": "approve", "diffId": i, "override": True, "overrideReason": "für den Test freigegeben"}, tok["L3"])[0]  # noqa: E731
            old = "Notfallzugang Administratorkonten Tresor GAMMA wird nach 12 Stunden gesperrt."
            self.assertEqual(approve(stage("Tresor.md", old, "L1")), 200)
            stage("Tresor.md", old.replace("12", "13"), "L1", "L2")  # waits
            rejected = stage("Tresor.md", old.replace("12", "14"), "L1", "L2")
            self.assertEqual(post({"action": "reject", "diffId": rejected, "reason": "nicht nötig"}, tok["L3"])[0], 200)
            stage("Konten.md", old.replace("12", "48").replace("GAMMA ", ""), "L1", "L2")  # its conflict quotes the text
            self.assertGreaterEqual(seen("L2").count("nach 12 Stunden"), 3)  # control: in force and readable
            self.assertEqual(approve(stage("Tresor.md", old.replace("12", "99"), "L3")), 200)
            self.assertNotIn("nach 12 Stunden", seen("L2"))
            self.assertIn("nach 12 Stunden", seen("L3"))

    def test_l2_sees_its_own_rejected_drafts_only(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, _):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}
            for who, doc in (("L2", "Empfang.md"), ("L3", "Lager.md")):
                diff = post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": "## §1 Zugang\nBesucher warten am Empfang.", "minRole": "L1"}, tok[who])[1]["diff"]["id"]
                self.assertEqual(post({"action": "reject", "diffId": diff, "reason": "nicht nötig"}, tok["L3"])[0], 200)

            def seen(who: str) -> list[str]:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok[who]}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return sorted(d["docName"] for d in json.loads(r.read())["diffs"])
            self.assertEqual((seen("L2"), seen("L3")), (["Empfang.md"], ["Empfang.md", "Lager.md"]))

    def test_denied_questions_are_for_l3(self) -> None:
        for engine in (True, False):  # each engine notes them itself
            with self.subTest(engine=engine), self.gateway(ev.PASSWORDS, engine=engine) as (post, data):
                tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}
                store = data / "pocket-ciso-db.json"
                db = json.loads(store.read_text(encoding="utf-8"))
                db["live_chunks"] = [{"id": "chk-1", "docName": "Vorstand.md", "section": "§1 Tresor", "minRole": "L3", "content": "Der Tresorcode wird alle 30 Tage geändert.", "updatedAt": "2026-01-01T00:00:00.000Z", "sha256": "0" * 64}]
                store.write_text(json.dumps(db), encoding="utf-8")

                def seen(who: str) -> tuple:
                    req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok[who]}"})
                    with urllib.request.urlopen(req, timeout=30) as r:
                        s = json.loads(r.read())
                    return [e for e in s["audit"] if e["action"] != "LIVE_BASELINE"], s["auditTotal"], s["integrity"]["entries"]
                before = seen("L2")
                self.assertEqual(post({"action": "query", "question": "Wie oft wird der Tresorcode geändert?"}, tok["L2"])[0], 200)
                self.assertEqual(seen("L2"), before)
                self.assertEqual([(e["action"], e["target"]) for e in seen("L3")[0]][-1], ("RBAC_DENIED", "Vorstand.md"))
                reports = {r: post({"action": "export_report"}, tok[r])[1]["report"] for r in ("L2", "L3")}
                self.assertEqual([len(reports[r].get("deniedQuestions", [])) for r in ("L2", "L3")], [0, 1])
                self.assertNotIn("RBAC_DENIED", json.dumps(reports["L2"]))

    def test_l2_sees_struck_text_of_its_own_drafts_only(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}
            for who, doc in (("L2", "Empfang.md"), ("L3", "Lager.md")):
                post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": "## §1 Zugang\nBesucher warten am Empfang.", "minRole": "L1"}, tok[who])
            store = data / "pocket-ciso-db.json"
            db = json.loads(store.read_text(encoding="utf-8"))
            for d in db["staged_diffs"]:  # as an upload with struck-out text leaves it
                d["struckText"] = [f"alt in {d['docName']}"]
            store.write_text(json.dumps(db), encoding="utf-8")
            for who, own in (("L2", [None, "alt in Empfang.md"]), ("L3", ["alt in Empfang.md", "alt in Lager.md"])):
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok[who]}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    shown = [d.get("struckText", [None])[0] for d in json.loads(r.read())["diffs"]]
                self.assertCountEqual(shown, own)

    def test_a_withdrawn_document_comes_back_with_its_role(self) -> None:
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}
            stage = lambda doc, n, role, who: post({"action": "stage_policy", "title": "Test", "targetDoc": doc, "newText": f"## §1 Code\nDer Tresorcode wird alle {n} Tage geändert.", "minRole": role}, tok[who])[1]["diff"]["id"]  # noqa: E731
            approve = lambda diff, **kw: post({"action": "approve", "diffId": diff, **kw}, tok["L3"])  # noqa: E731
            self.assertEqual(approve(stage("Tresor Vorstand.md", 30, "L3", "L3"))[0], 200)
            self.assertEqual(post({"action": "withdraw", "docName": "Tresor Vorstand.md", "reason": "Ersatzlos gestrichen"}, tok["L3"])[0], 200)
            (data.parent / "inbox").mkdir(exist_ok=True)
            (data.parent / "inbox" / "Tresor_Vorstand_v2.md").write_text("## §1 Code\nDer Tresorcode wird alle 40 Tage geändert.\n", encoding="utf-8")
            [staged] = post({"action": "sync_inbox"}, tok["L2"])[1]["report"]["staged"]
            db = json.loads((data / "pocket-ciso-db.json").read_text(encoding="utf-8"))
            self.assertEqual([h["minRole"] for d in db["staged_diffs"] for h in d["hunks"]], ["L3"])
            self.assertEqual(approve(staged["diffId"], minRole="L2")[1]["code"], "ROLE_REASON_REQUIRED")
            db = json.loads((data / "pocket-ciso-db.json").read_text(encoding="utf-8"))
            self.assertEqual([h["minRole"] for d in db["staged_diffs"] for h in d["hunks"]], ["L3"])  # the refused approval changed nothing
            upload = stage("Tresor Vorstand v3.md", 50, "L1", "L2")
            self.assertEqual(approve(upload)[1]["code"], "ROLE_REASON_REQUIRED")
            self.assertEqual(approve(upload, minRole="L2")[1]["code"], "ROLE_REASON_REQUIRED")
            self.assertEqual(approve(upload, minRole="L3")[0], 200)
            other = stage("Kantine.md", 60, "L1", "L2")  # control: another document is free
            self.assertNotEqual(approve(other)[1].get("code"), "ROLE_REASON_REQUIRED")

    def test_random_sequences_leave_exactly_the_submitted_version(self) -> None:
        out = subprocess.run(["node", str(ev.ROOT / "eval/tests/staging_sequences.cjs"), sys.executable, "60"], capture_output=True, text=True, timeout=180)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_a_dropped_section_is_a_change(self) -> None:
        """Nothing else changed: the diff has no hunk, still shows what ends, and ends it with the approval."""
        rules = {n: f"## §{n} {t}\n{r}\n\n" for n, t, r in ((1, "Tresor", "Der Tresor wird jeden Abend verschlossen."), (2, "Besuch", "Besucher tragen sichtbar einen Ausweis."), (3, "Drohnen", "Drohnenflüge über dem Gelände sind verboten."))}
        with self.gateway(ev.PASSWORDS, engine=True) as (post, data):
            tok = {r: post({"action": "authenticate", "role": r, "password": ev.PASSWORDS[r]})[1]["token"] for r in ("L2", "L3")}
            inbox = data.parent / "inbox"
            inbox.mkdir(exist_ok=True)

            def submit(name: str, *numbers: int) -> dict:
                (inbox / name).write_text("".join(rules[n] for n in numbers), encoding="utf-8")
                return post({"action": "sync_inbox"}, tok["L3"])[1]["report"]

            def diffs(role: str) -> list[dict]:
                req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {tok[role]}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())["diffs"]

            def live(name: str) -> list[str]:
                db = json.loads((data / "pocket-ciso-db.json").read_text(encoding="utf-8"))
                return sorted(c["section"] for c in db["live_chunks"] if c["docName"] == name)

            for name, role in (("Hausordnung.md", "L1"), ("Geheimschutz.md", "L3")):
                first = submit(name, 1, 2, 3)["staged"][0]["diffId"]
                post({"action": "decide_replacement", "diffId": first, "beside": ["Hausordnung.md"]}, tok["L3"])  # the same text, another document
                self.assertEqual(post({"action": "approve", "diffId": first, "minRole": role, "override": True, "overrideReason": "für den Test freigegeben"}, tok["L3"])[0], 200)
                [staged] = submit(name, 1, 2)["staged"]
                self.assertEqual(live(name), ["§1 Tresor", "§2 Besuch", "§3 Drohnen"])  # until the approval
                [diff] = [d for d in diffs("L3") if d["id"] == staged["diffId"]]
                self.assertEqual((diff["hunks"], len(diff["removedChunkIds"]), diff["replacesDoc"]), ([], 1, name))
                self.assertIn("1 entfallen", diff["summary"])
                self.assertEqual([d["id"] for d in diffs("L2") if d["id"] == diff["id"]], [diff["id"]] if role == "L1" else [])
                self.assertEqual(post({"action": "approve", "diffId": diff["id"]}, tok["L3"])[0], 200)
                self.assertEqual(live(name), ["§1 Tresor", "§2 Besuch"])
                (inbox / name).write_text(rules[1] + rules[2] + "\n\n", encoding="utf-8")  # other bytes, same text
                self.assertEqual(post({"action": "sync_inbox"}, tok["L3"])[1]["report"]["staged"], [])
                self.assertEqual([d for d in diffs("L3") if d["docName"] == name], [])

            # an unchanged document ends no similarly named one
            path = data / "pocket-ciso-db.json"
            db = json.loads(path.read_text(encoding="utf-8"))
            db["live_chunks"].append({**db["live_chunks"][0], "id": "chk-lager", "docName": "Hausordnung_Lager.md", "section": "§9 Lager", "content": "Gabelstapler fahren im Schritttempo.", "minRole": "L1"})
            path.write_text(json.dumps(db, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(submit("Hausordnung.md", 1, 2)["staged"], [])

            # a retry is the diff that already waits, another dropped section is not
            def upload(*numbers: int) -> dict:
                fields = {"action": "stage_file", "minRole": "L1", "replaces": "Hausordnung.md"}
                body = "".join(f'--x\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items())
                body += '--x\r\nContent-Disposition: form-data; name="file"; filename="Hausordnung_v2.md"\r\nContent-Type: text/markdown\r\n\r\n' + "".join(rules[n] for n in numbers) + "\r\n--x--\r\n"
                req = urllib.request.Request(f"{self.base}/api/v1", data=body.encode(), headers={"Content-Type": "multipart/form-data; boundary=x", "Authorization": f"Bearer {tok['L3']}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())["diff"]["id"]
            ids = [upload(1), upload(2), upload(2)]
            self.assertEqual((len(set(ids)), ids[1] == ids[2]), (2, True))

    def test_question_notices_a_changed_database_file(self) -> None:
        """The gateway parses the file before a question only when it changed; a lost or damaged one is still reported."""
        class Engine(http.server.BaseHTTPRequestHandler):
            def reply(self) -> None:
                data = json.dumps({"ok": True, "python": True, "ollama": {"connected": True}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = reply

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"]))
                self.reply()

            def log_message(self, *_: object) -> None:
                pass
        backend = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Engine)
        threading.Thread(target=backend.serve_forever, daemon=True).start()
        try:
            with self.gateway(ev.PASSWORDS, PYTHON_BACKEND_URL=f"http://127.0.0.1:{backend.server_port}") as (post, data):
                question, path = {"action": "query", "question": "Wie oft wird gesichert?"}, data / "pocket-ciso-db.json"
                self.assertEqual([post(question)[0] for _ in range(2)], [200, 200])
                good = path.read_bytes()
                path.write_bytes(good[:-20])
                self.assertEqual(post(question)[1]["code"], "DB_CORRUPT")
                path.write_bytes(good)
                self.assertEqual(post(question)[0], 200)
                path.unlink()
                self.assertEqual(post(question)[1]["code"], "DB_MISSING")
        finally:
            backend.shutdown()
            backend.server_close()

    def test_import_still_running_is_no_timeout_error(self) -> None:
        """A fake Python backend that is alive but needs 4 s for the inbox sync; the gateway import timeout is set to 2 s."""
        class Slow(http.server.BaseHTTPRequestHandler):
            def reply(self, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self.reply({"ok": True, "python": True, "ollama": {"connected": True}})

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path == "/stage-file":  # forwarded upload: boundary and file content arrive intact
                    return self.reply({"ok": True, "ct": self.headers.get("Content-Type"), "seen": b"Backups werden t" in body})
                time.sleep(4)
                self.reply({"ok": True, "report": {"inbox": "data/inbox", "scanned": 0, "staged": [], "skipped": [], "failed": []}})

            def log_message(self, *_: object) -> None:
                pass

        backend = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=backend.serve_forever, daemon=True).start()
        try:
            with self.gateway(ev.PASSWORDS, PYTHON_BACKEND_URL=f"http://127.0.0.1:{backend.server_port}", POCKET_CISO_IMPORT_TIMEOUT_S="2") as (post, _):
                l2 = post({"action": "authenticate", "role": "L2", "password": ev.PASSWORDS["L2"]})[1]["token"]
                status, body = post({"action": "sync_inbox"}, l2)
                self.assertEqual((status, body.get("code")), (202, "STILL_RUNNING"))
                files = {"file": ("Backup.md", "## §1 Fristen\nBackups werden täglich erstellt.\n".encode())}
                form = {"action": "stage_file", "minRole": "L2"}
                boundary = "----pcisotest"
                parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in form.items()]
                parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{n}"\r\nContent-Type: text/markdown\r\n\r\n'.encode() + d + b"\r\n" for n, d in files.values()]
                data = b"".join(parts) + f"--{boundary}--\r\n".encode()
                req = urllib.request.Request(f"{self.base}/api/v1", data=data, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "Authorization": f"Bearer {l2}"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    out = json.loads(r.read())
                self.assertTrue(out["seen"])
                self.assertTrue(out["ct"].startswith("multipart/form-data; boundary="))
        finally:
            backend.shutdown()

    def test_l2_never_reads_an_l3_clause_through_a_sync_ticket(self) -> None:
        with self.gateway(ev.PASSWORDS) as (post, data):
            l2 = post({"action": "authenticate", "role": "L2", "password": ev.PASSWORDS["L2"]})[1]["token"]
            l3 = post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["token"]
            path = data / "pocket-ciso-db.json"
            db = json.loads(path.read_text(encoding="utf-8"))
            secret = "Vorstandsboni betragen 40 Prozent des Gewinns."
            db["live_chunks"].append({"id": "chk-v1", "docName": "Vorstand_Boni.md", "section": "§1 Boni", "minRole": "L3", "content": secret,
                                      "updatedAt": "2026-01-01T00:00:00.000Z", "sha256": "0" * 64, "approvedBy": "ciso@company.at"})
            db["staged_diffs"].append({"id": "diff-t1", "title": "Boni neu", "docName": "Boni_Regel.md", "replacesDoc": None, "author": "x", "uploadedAt": "2026-01-01T00:00:00.000Z",
                                       "summary": "", "sha256": "1" * 64, "targetCollection": "c", "status": "pending", "decidedAt": None, "decidedBy": None, "decisionNote": None,
                                       "hunks": [{"id": "h-1", "section": "§1 Boni", "minRole": "L2", "oldChunkId": None, "oldDocName": None, "oldSection": None, "oldContent": None, "newContent": "Boni betragen 10 Prozent."}],
                                       "removedChunkIds": [], "conflicts": [{"id": "cf-1", "chunkId": "chk-v1", "docName": "Vorstand_Boni.md", "section": "§1 Boni", "quote": secret,
                                                                             "message": "Konflikt", "similarity": 0.9, "severity": "high", "status": "open", "ticketId": None}]})
            # both roles see this notice, only L3 the section it points to
            db["staged_diffs"][-1]["hunks"].append({**db["staged_diffs"][-1]["hunks"][0], "id": "h-2", "minRole": "L3"})
            db["staged_diffs"][-1]["conflicts"] += [{**db["staged_diffs"][-1]["conflicts"][0], "id": f"cf-{h}", "kind": "downgrade", "chunkId": "", "quote": "L2", "hunkId": h} for h in ("h-1", "h-2")]
            db["staged_diffs"][-1] |= {"base": "2" * 64, "baseDocs": ["Boni_Regel.md"]}
            # a version that only drops the section above: no hunks, L3 must see it to decide on it
            db["staged_diffs"].append({**db["staged_diffs"][-1], "id": "diff-t2", "docName": "Vorstand_Boni.md", "hunks": [], "conflicts": [], "removedChunkIds": ["chk-v1"]})
            # L3 has decided that a draft L2 may read replaces a document L2 may not
            db["staged_diffs"].append({**db["staged_diffs"][0], "id": "diff-t3", "author": "admin@company.at (L2)", "docName": "Boni_v2.md", "replacesDoc": "Vorstand_Boni.md", "submitterRole": "L3", "replacement": "replaces", "similarDocs": ["Vorstand_Boni.md"],
                                       "ownBeside": ["Vorstand_Boni.md"], "summary": "7 entfallen", "hunks": [], "removedChunkIds": ["chk-v1"], "submitted": {"minRole": "L2", "partial": False, "sections": [{"id": "h-1", "section": "§1", "content": "Text"}]},
                                       "conflicts": [{**db["staged_diffs"][0]["conflicts"][0], "id": "cf-3", "kind": "downgrade", "chunkId": "", "quote": "L3 → L2", "minRole": "L3"}]})
            path.write_text(json.dumps(db), encoding="utf-8")
            self.assertEqual(post({"action": "create_sync_ticket", "diffId": "diff-t1", "conflictId": "cf-1"}, l3)[0], 200)
            req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {l2}"})
            with urllib.request.urlopen(req, timeout=30) as r:
                snap = json.loads(r.read())
            self.assertEqual([d["id"] for d in snap["diffs"]], ["diff-t1", "diff-t3"])  # control: L2 sees the pending diff
            req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {l3}"})
            with urllib.request.urlopen(req, timeout=30) as r:
                full = json.loads(r.read())["diffs"]
            self.assertEqual([d["id"] for d in full], ["diff-t1", "diff-t2", "diff-t3"])
            points = lambda d: {c["id"]: c.get("hunkId") for c in d["conflicts"] if c.get("kind")}  # noqa: E731
            self.assertEqual(points(full[0]), {"cf-h-1": "h-1", "cf-h-2": "h-2"})
            self.assertEqual(points(snap["diffs"][0]), {"cf-h-1": "h-1", "cf-h-2": None})
            self.assertEqual([("base" in d, "baseDocs" in d) for d in (full[0], snap["diffs"][0])], [(True, True), (False, False)])
            self.assertEqual((full[2]["similarDocs"], full[2]["replacement"], full[2]["replacesDoc"], "submitted" in full[2]), (["Vorstand_Boni.md"], "replaces", "Vorstand_Boni.md", False))
            decided = snap["diffs"][1]
            self.assertEqual((decided["replacesDoc"], decided["removedChunkIds"], decided["conflicts"], decided["summary"]), (None, [], [], "1 Abschnitt(e) eingereicht"))
            self.assertEqual([(h["id"], h["newContent"], h["oldContent"]) for h in decided["hunks"]], [("h-1", "Text", None)])  # as submitted
            self.assertFalse({"submitted", "similarDocs", "replacement", "ownBeside", "submitterRole"} & set(decided))
            self.assertNotIn("Vorstand_Boni", json.dumps(decided, ensure_ascii=False))
            self.assertNotIn("40 Prozent", json.dumps(snap, ensure_ascii=False))
            self.assertEqual(snap["tickets"], [])  # the ticket names a document L2 may not see


if __name__ == "__main__":
    unittest.main()
