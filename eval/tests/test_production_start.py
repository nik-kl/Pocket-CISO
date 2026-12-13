"""Production start: the gateway refuses the demo passwords. Runs the real Next.js build (skipped without `npm run build`)."""
from __future__ import annotations

import json
import tempfile
from contextlib import contextmanager
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import helpers  # noqa: F401  (sys.path, test env)
import eval as ev

NEXT = ev.ROOT / "node_modules" / ".bin" / "next"


@unittest.skipUnless((ev.ROOT / ".next" / "BUILD_ID").exists() and NEXT.exists(), "needs npm run build")
class ProductionStart(unittest.TestCase):
    @contextmanager
    def gateway(self, passwords: dict[str, str], **extra_env: str):
        """Starts the gateway in production mode with these role passwords; yields post(payload) and the data dir."""
        with tempfile.TemporaryDirectory() as tmp:
            env = {**ev.base_env(Path(tmp), "node"), "NODE_ENV": "production", "PYTHON_BACKEND_URL": ev.DEAD_URL,
                   "POCKET_CISO_L2_PASSWORD": passwords["L2"], "POCKET_CISO_L3_PASSWORD": passwords["L3"], **extra_env}
            port = ev.free_port()
            proc = ev.start([str(NEXT), "start", "-p", str(port), "-H", "127.0.0.1"], env, ev.ROOT, Path(tmp) / "next.log")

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
                yield post, Path(tmp) / "data"
            finally:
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
        with self.gateway(ev.PASSWORDS) as (post, data):
            inbox = data.parent / "inbox"
            inbox.mkdir(exist_ok=True)
            (inbox / "Langes_Handbuch.md").write_text("".join(f"## §{n} Regel {n}\nRegel {n} gilt ab Stufe {n}.\n\n" for n in range(1, 206)), encoding="utf-8")
            l2 = post({"action": "authenticate", "role": "L2", "password": ev.PASSWORDS["L2"]})[1]["token"]
            l3 = post({"action": "authenticate", "role": "L3", "password": ev.PASSWORDS["L3"]})[1]["token"]
            status, body = post({"action": "sync_inbox"}, l2)
            staged = body["report"]["staged"]
            self.assertEqual((status, staged[0].get("truncated")), (200, "200 von 205 Abschnitten"))
            status, body = post({"action": "approve", "diffId": staged[0]["diffId"]}, l3)
            self.assertEqual((status, body.get("code")), (409, "CONFLICT_UNRESOLVED"))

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
            path.write_text(json.dumps(db), encoding="utf-8")
            self.assertEqual(post({"action": "create_sync_ticket", "diffId": "diff-t1", "conflictId": "cf-1"}, l3)[0], 200)
            req = urllib.request.Request(f"{self.base}/api/v1", headers={"Authorization": f"Bearer {l2}"})
            with urllib.request.urlopen(req, timeout=30) as r:
                snap = json.loads(r.read())
            self.assertEqual([d["id"] for d in snap["diffs"]], ["diff-t1"])  # control: L2 sees the pending diff
            self.assertNotIn("40 Prozent", json.dumps(snap, ensure_ascii=False))
            self.assertEqual(snap["tickets"], [])  # the ticket names a document L2 may not see


if __name__ == "__main__":
    unittest.main()
