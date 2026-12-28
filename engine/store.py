"""Shared JSON DB (cross-process lock with the Node app), vector store, audit trail, HMAC tokens and RBAC checks."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import numpy as np
import os
import re
import secrets
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import (
    AUTH_SECRET_PATH, ApiError, DATA_DIR, DB_PATH, DEMO_MODE, GENESIS, HASH_ID, LOCK_DIR,
    ROLE_RANK, VEC_PATH, now_iso, sha256,
)
from .llm import EMBEDDER


def _lock_owner(lock: Path) -> str | None:
    try:
        return (lock / "owner").read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _steal_stale_lock(lock: Path, stale: float) -> None:
    """Mirror of stealStaleLock in src/lib/db/store.ts: an atomic rename has exactly one winner; we verify the owner we judged stale."""
    try:
        age = time.time() - lock.stat().st_mtime
    except OSError:
        return
    if age <= stale:
        return
    seen = _lock_owner(lock)
    head = seen.split(":")[0] if seen else ""
    if head.isdigit() and _pid_alive(int(head)) and age <= stale * 10:
        return  # slow but alive
    parked = lock.with_name(f"{lock.name}.stale-{secrets.token_hex(4)}")
    try:
        os.rename(lock, parked)
    except OSError:
        return  # somebody else won the steal
    if _lock_owner(parked) == seen:
        shutil.rmtree(parked, ignore_errors=True)
        return
    try:  # we moved a fresh lock: put it back
        os.rename(parked, lock)
    except OSError:
        shutil.rmtree(parked, ignore_errors=True)


@contextmanager
def file_lock(timeout: float = 10.0, stale: float = 60.0) -> Iterator[None]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    token = f"{os.getpid()}:{secrets.token_hex(6)}"
    while True:
        try:
            os.mkdir(LOCK_DIR)
            break
        except FileExistsError:
            _steal_stale_lock(LOCK_DIR, stale)
            if time.monotonic() > deadline:
                raise ApiError(503, "DB_LOCKED", "Datenbank ist gesperrt — bitte erneut versuchen.")
            time.sleep(0.02)
    try:
        (LOCK_DIR / "owner").write_text(token, encoding="utf-8")
    except OSError:
        pass
    try:
        yield
    finally:
        if _lock_owner(LOCK_DIR) == token:  # compare before remove: never delete a lock someone else owns now
            shutil.rmtree(LOCK_DIR, ignore_errors=True)


def read_db() -> dict[str, Any]:
    try:
        db = json.loads(DB_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if not DEMO_MODE and ((DATA_DIR / ".db-initialized").exists() or VEC_PATH.exists()):  # marker: src/lib/db/store.ts
            raise ApiError(503, "DB_MISSING", "Datenbank fehlt, obwohl der Datenordner schon benutzt wurde — Datenordner prüfen oder Sicherung einspielen.")
        raise ApiError(503, "DB_NOT_READY", "Es gibt noch keine Datenbank. Sie entsteht beim ersten Start: zuerst `npm run serve`.")
    except ValueError:  # no JSON or no UTF-8
        raise ApiError(500, "DB_CORRUPT", "pocket-ciso-db.json ist beschädigt.")
    if "meta" not in db or "live_chunks" not in db:
        raise ApiError(500, "DB_CORRUPT", "Datenbank-Schema ungültig.")
    db["meta"].pop("secret", None)
    return db


_SECRET_CACHE: tuple[int, str] | None = None  # (mtime_ns of data/.auth-secret or 0 for env secrets, secret)


def auth_secret() -> str:
    """Cached; the demo secret file is re-read only when its mtime changes (e.g. data dir wiped while running)."""
    global _SECRET_CACHE
    try:
        mtime = 0 if os.getenv("POCKET_CISO_SECRET", "").strip() else AUTH_SECRET_PATH.stat().st_mtime_ns
    except OSError:
        mtime = -1
    if _SECRET_CACHE is None or _SECRET_CACHE[0] != mtime:
        secret = _load_auth_secret()
        try:
            mtime = 0 if os.getenv("POCKET_CISO_SECRET", "").strip() else AUTH_SECRET_PATH.stat().st_mtime_ns
        except OSError:
            mtime = -1
        _SECRET_CACHE = (mtime, secret)
    return _SECRET_CACHE[1]


def _load_auth_secret() -> str:
    configured = os.getenv("POCKET_CISO_SECRET", "").strip()
    if configured:
        if len(configured) < 32:
            raise ApiError(500, "AUTH_CONFIG_INVALID", "POCKET_CISO_SECRET muss mindestens 32 Zeichen lang sein.")
        return configured
    if not DEMO_MODE:
        raise ApiError(500, "AUTH_CONFIG_MISSING", "POCKET_CISO_SECRET muss außerhalb des Demo-Modus gesetzt sein.")
    try:
        existing = AUTH_SECRET_PATH.read_text(encoding="utf-8").strip()
        if len(existing) >= 32:
            return existing
    except FileNotFoundError:
        pass
    except OSError as e:
        raise ApiError(500, "AUTH_SECRET_UNREADABLE", f"Auth-Secret konnte nicht gelesen werden: {type(e).__name__}") from e
    AUTH_SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    generated = secrets.token_hex(32)
    try:
        fd = os.open(AUTH_SECRET_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return AUTH_SECRET_PATH.read_text(encoding="utf-8").strip()
    try:
        os.write(fd, generated.encode("utf-8"))
    finally:
        os.close(fd)
    return generated


def _atomic_write(path: Path, payload: str) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # audit data: owner-only
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())  # on disk before the rename: a crash must not leave an empty file in place of the old one
    os.replace(tmp, path)


def write_db(db: dict[str, Any]) -> None:
    payload = json.dumps(db, indent=2, ensure_ascii=False)
    try:
        payload.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate (e.g. half an emoji stored by Node): escape like JSON.stringify, never block the write
        payload = json.dumps(db, indent=2)
    _atomic_write(DB_PATH, payload)


@contextmanager
def locked_db() -> Iterator[dict[str, Any]]:
    """Read-modify-write under the cross-process lock. Persists even when an ApiError aborts (audit entries survive)."""
    with file_lock():
        db = read_db()
        before = json.dumps(db, sort_keys=True)
        try:
            yield db
        except ApiError:
            if json.dumps(db, sort_keys=True) != before:
                write_db(db)
            raise
        if json.dumps(db, sort_keys=True) != before:
            write_db(db)


def _packed(vecs: dict[str, np.ndarray]) -> dict[str, str]:
    """float32 as base64: a tenth of the time and half the size of written-out numbers. An approval writes this file while everybody waits."""
    return {k: base64.b64encode(np.asarray(v, dtype="<f4").tobytes()).decode("ascii") for k, v in vecs.items()}


def _unpacked(raw: dict[str, Any]) -> dict[str, np.ndarray]:
    """Also of a file from before: lists of numbers."""
    return {k: np.frombuffer(base64.b64decode(v), dtype="<f4") if isinstance(v, str) else np.asarray(v, dtype=np.float32) for k, v in raw.items()}


class VectorStore:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.engine: str | None = None
        self.vecs: dict[str, np.ndarray] = {}
        self.stash: dict[str, dict[str, np.ndarray]] = {}  # expensive Ollama vector set kept while the hash engine is active (Ollama flapping)
        self.lexical: dict[str, Any] | None = None  # BM25 terms/spans of the live chunks (built at approval time, see LexIndex)
        self._mtime: float | None = None

    def reload(self) -> None:
        try:
            mt = VEC_PATH.stat().st_mtime
        except FileNotFoundError:
            self.engine, self.vecs, self.lexical, self._mtime = None, {}, None, None
            return
        if mt == self._mtime:
            return
        try:
            raw = json.loads(VEC_PATH.read_text(encoding="utf-8"))
            self.engine = raw.get("engine")
            self.vecs = _unpacked(raw.get("vectors", {}))
            self.stash = {e: _unpacked(vs) for e, vs in raw.get("stash", {}).items()}
            self.lexical = raw.get("lexical")
        except Exception:
            self.engine, self.vecs, self.lexical = None, {}, None
        self._mtime = mt

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "engine": self.engine,
            "dim": int(next(iter(self.vecs.values())).shape[0]) if self.vecs else 0,
            "updatedAt": now_iso(),
            "vectors": _packed(self.vecs),
            "stash": {e: _packed(vs) for e, vs in self.stash.items()},
            "lexical": self.lexical,
        }
        _atomic_write(VEC_PATH, json.dumps(payload))
        self._mtime = VEC_PATH.stat().st_mtime

    def count(self) -> int:
        """For /health, which must answer while the index is being built or saved: else the gateway takes the engine for dead."""
        if self.lock.acquire(blocking=False):
            try:
                self.reload()
            finally:
                self.lock.release()
        return len(self.vecs)


VECTORS = VectorStore()
EMBED_PORTION = 256  # texts per embed() call when the index is built: what is done survives an outage


def window_key(text: str) -> str:
    return f"win:{sha256(text)[:32]}"  # by content: a changed neighbour makes a new window


def _needed(db: dict[str, Any], staged: bool = True) -> dict[str, str]:
    needed: dict[str, str] = {c["id"]: c["content"] for c in db["live_chunks"]}
    for d in db["staged_diffs"] if staged else ():
        if d["status"] == "pending":
            needed |= {f"stg:{h['id']}": h["newContent"] for h in d["hunks"]} | {f"stg:{s['id']}": s["content"] for s in d.get("submitted", {}).get("sections", [])}
    return needed


def embed_missing(texts: dict[str, str]) -> bool:
    """Vectors for the keys that have none, in the space in use. The model is called without the lock questions wait on,
    only saving a portion takes it. False: the model went away before all were there."""
    while True:
        with VECTORS.lock:
            VECTORS.reload()
            eid = VECTORS.engine
            missing = [k for k in texts if k not in VECTORS.vecs][:EMBED_PORTION]
        if not missing or not eid:
            return True
        arr = EMBEDDER.embed([texts[k] for k in missing], "document", eid)
        if arr is None:
            return False
        with VECTORS.lock:
            VECTORS.reload()
            if VECTORS.engine == eid:  # else a question changed the space meanwhile: again in that one
                VECTORS.vecs |= zip(missing, arr)
                VECTORS.save()


def _windows(db: dict[str, Any]) -> dict[str, str]:
    from .search.dense import section_windows  # dense imports this module
    return dict(section_windows(db["live_chunks"]).values())


_BUILD = threading.Lock()  # one build at a time


def build_window_vectors() -> None:
    """The second vector of every chunk (its section window), for the passages shown. Runs beside questions and approvals:
    the model is called without the lock they wait on, only saving a portion takes it. Until a vector is there the passages
    are ranked without it. Afterwards vectors nothing needs any more are removed."""
    with _BUILD:
        db = read_db()
        eid, _ = ensure_vectors(db, staged=False)  # the chunks themselves, as the first question would
        while eid.startswith("ollama:"):
            windows = _windows(db)
            with VECTORS.lock:
                VECTORS.reload()
                missing = [k for k in windows if k not in VECTORS.vecs][:EMBED_PORTION]
            if not missing or VECTORS.engine != eid:
                break
            arr = EMBEDDER.embed([windows[k] for k in missing], "document", eid)
            if arr is None:
                break
            with VECTORS.lock:
                VECTORS.reload()
                if VECTORS.engine != eid:
                    break
                VECTORS.vecs |= zip(missing, arr)
                VECTORS.save()
            db = read_db()  # an approval since then: go on with what is in force now
        prune_vectors()


def prune_vectors() -> None:
    """Remove vectors of texts that are gone. Under the database lock, so the database read here is the one in force: an
    approval holds that lock from its first change to the vectors until the database is written."""
    with file_lock():
        db = read_db()
        with VECTORS.lock:
            VECTORS.reload()
            needed = _needed(db) | (_windows(db) if (VECTORS.engine or "").startswith("ollama:") else {})
            stale = [i for i in VECTORS.vecs if i not in needed]
            for i in stale:
                del VECTORS.vecs[i]
            if stale:
                VECTORS.save()


def windows_missing() -> bool:
    """The search model answers, no build runs and a section window has no vector yet (the model was off at the start)."""
    if _BUILD.locked() or not (VECTORS.engine or "").startswith("ollama:"):
        return False
    return any(k not in VECTORS.vecs for k in _windows(cached_db()))


def start_vector_build() -> None:
    def run() -> None:
        try:
            build_window_vectors()
        except Exception:  # no database yet, lock held too long, no model: the next start, approval or question tries again
            pass
    threading.Thread(target=run, name="vectors", daemon=True).start()


def ensure_vectors(db: dict[str, Any], force_hash: bool = False, staged: bool = True) -> tuple[str, dict[str, np.ndarray]]:
    """Give every live chunk and pending staged hunk of the DB a vector. Returns (engine_id, vectors). Never removes one:
    the DB a question read may be older than the last approval, and its vectors would be the ones removed. A question
    passes staged=False: it reads live chunks only, and an approval takes the staged vectors away before the DB says so,
    which made a question in between compute them again while every other question waited."""
    needed = _needed(db, staged)
    with VECTORS.lock:
        for attempt in range(2):
            eid = HASH_ID if (force_hash or attempt == 1) else EMBEDDER.engine_id()
            VECTORS.reload()
            changed = False
            if VECTORS.engine != eid:
                if VECTORS.engine and VECTORS.engine.startswith("ollama:") and VECTORS.vecs:
                    VECTORS.stash = {VECTORS.engine: VECTORS.vecs}  # keep the costly set; restored when Ollama returns
                restored = VECTORS.stash.pop(eid, {}) if eid.startswith("ollama:") else {}
                VECTORS.engine, VECTORS.vecs, changed = eid, restored, True
            missing = [i for i in needed if i not in VECTORS.vecs]
            for n in range(0, len(missing), EMBED_PORTION):
                part = missing[n : n + EMBED_PORTION]
                arr = EMBEDDER.embed([needed[i] for i in part], "document", eid)
                if arr is None:
                    break
                VECTORS.vecs |= zip(part, arr)
                changed = True
            if any(i not in VECTORS.vecs for i in missing):  # Ollama died mid-way → retry in hash space
                VECTORS.save()  # the portions done: the next round keeps them in the stash
                continue
            if changed:
                VECTORS.save()
            return eid, dict(VECTORS.vecs)
    raise ApiError(500, "EMBED_FAILED", "Der Suchindex konnte nicht berechnet werden. Bitte später erneut versuchen.")


def audit_anchor(count: int, head: str) -> str:
    return hmac.new(auth_secret().encode("utf-8"), f"audit-anchor|{count}|{head}".encode("utf-8"), hashlib.sha256).hexdigest()


def live_hash(chunks: list[dict[str, Any]]) -> str:
    """Hash of everything a reader or the role filter relies on; byte-identical to liveHash in src/lib/db/audit.ts."""
    rows = [[c["id"], c["docName"], c["section"], c["minRole"], c["content"], c["updatedAt"], c.get("approvedBy"), c.get("instr")] for c in sorted(chunks, key=lambda c: c["id"])]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "backslashreplace")).hexdigest()


def recorded_live_hash(db: dict[str, Any]) -> str | None:
    """The live texts as the audit chain last recorded them (baseline or approval)."""
    for e in reversed(db["audit_logs"]):
        m = re.search(r"Bestand ([0-9a-f]{64})$", e["detail"]) if e["action"] in ("APPROVED_AND_MERGED", "DOCUMENT_WITHDRAWN", "LIVE_BASELINE") else None
        if m:
            return m[1]
    return None


def append_audit(db: dict[str, Any], actor: str, role: str, action: str, target: str, status: str, detail: str = "") -> None:
    """Appends a hash-chained entry. The head anchor is re-signed only if it matched the head before (a fresh, empty log
    excepted); a cut or rewritten log stays visible: one ANCHOR_BROKEN entry, the anchor is left as it is."""
    meta = db["meta"]
    logs = db["audit_logs"]
    intact = meta.get("auditAnchor") == audit_anchor(len(logs), logs[-1]["hash"] if logs else GENESIS) or not (logs or meta.get("auditAnchor") or meta["nextAudit"] > 1)
    if not intact and not meta.get("anchorBroken"):
        meta["anchorBroken"] = now_iso()
        append_audit(db, "system@pocket-ciso", "SYSTEM", "ANCHOR_BROKEN", "audit_logs", "FAILED",
                     f"Anker passt nicht zum Kettenkopf ({len(logs)} Einträge): nicht neu signiert")
    n = meta["nextAudit"]
    meta["nextAudit"] = n + 1
    prev = db["audit_logs"][-1]["hash"] if db["audit_logs"] else GENESIS
    e = {"id": f"AUD-{n:04d}", "timestamp": now_iso(), "actor": actor, "role": role, "action": action, "target": target, "status": status, "detail": detail, "prevHash": prev, "hash": "", "v": 2}
    # v2: JSON array (unambiguous field boundaries) — byte-identical to JSON.stringify in src/lib/db/audit.ts
    e["hash"] = sha256(json.dumps([prev, e["id"], e["timestamp"], actor, role, action, target, status, detail], ensure_ascii=False, separators=(",", ":")))
    db["audit_logs"].append(e)
    if intact:
        meta["auditAnchor"] = audit_anchor(len(db["audit_logs"]), e["hash"])


_DENIALS: dict[str, tuple[float, int]] = {}
DENIAL_WINDOW_S = 60.0


def append_denial(db: dict[str, Any], actor: str, role: str, action: str, target: str, detail: str) -> None:
    """Sampled denial audit (mirrors appendDenial in src/lib/db/auth.ts): ≤ 1 entry per actor/action/target-prefix per minute."""
    key = f"{actor}|{action}|{target.split(':')[0]}"
    now = time.time()
    last, dropped = _DENIALS.get(key, (0.0, 0))
    if now - last < DENIAL_WINDOW_S:
        _DENIALS[key] = (last, dropped + 1)
        return
    _DENIALS[key] = (now, 0)
    suffix = f" (+{dropped} gleichartige Ablehnungen unterdrückt)" if dropped else ""
    if action != "RBAC_DENIED":
        append_audit(db, actor, role, action, target, "DENIED", detail + suffix)
        return
    asked = db.setdefault("denied_questions", [])  # a list of its own for L3: every reader of the audit log needs its whole chain
    asked.append({"id": f"DEN-{len(asked) + 1:04d}", "timestamp": now_iso(), "actor": actor, "role": role, "action": action, "target": target,
                  "status": "DENIED", "detail": detail + suffix, "prevHash": "", "hash": ""})


TOKEN_TTL_MS = 8 * 3600 * 1000  # same in src/lib/db/types.ts


def verify_token(secret: str, token: str | None) -> tuple[str, str | None] | None:
    """(role, e-mail of the person or None for a shared role login); ROLE.expiry[.base64url(email)].mac, see src/lib/db/auth.ts."""
    if not token:
        return None
    parts = token.split(".")
    if len(parts) not in (3, 4) or parts[0] not in ("L2", "L3"):
        return None
    role, exp, sig = parts[0], parts[1], parts[-1]
    expected = hmac.new(secret.encode("utf-8"), ".".join(parts[:-1]).encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig.encode("utf-8"), expected.encode("utf-8")):
        return None
    try:
        email = base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4)).decode("utf-8") if len(parts) == 4 else None
        return (role, email) if int(exp) > time.time() * 1000 else None
    except ValueError:
        return None


def _account_fields(a: dict[str, Any]) -> str:
    return json.dumps([a["email"], a["role"], a["salt"], a["hash"], a["initialUntil"], a["disabled"], a["since"]], ensure_ascii=False, separators=(",", ":"))


def account_signature(a: dict[str, Any]) -> str:
    """Byte-identical to signature() in src/lib/db/accounts.ts: write access to the database file alone does not make an account."""
    return hmac.new(auth_secret().encode("utf-8"), f"account|{_account_fields(a)}".encode("utf-8"), hashlib.sha256).hexdigest()


def find_account(db: dict[str, Any], email: str) -> dict[str, Any] | None:
    return next((a for a in db.get("accounts", []) if a["email"] == email and hmac.compare_digest(str(a["sig"]).encode("utf-8"), account_signature(a).encode("utf-8"))), None)


def accounts_hash(db: dict[str, Any]) -> str:
    return sha256("|".join(_account_fields(a) + a["sig"] for a in db.get("accounts", [])))


def _unchanged_since(db: dict[str, Any], start: int) -> bool:
    """Audit entries from `start` to the signed head are the ones that were written."""
    logs = db["audit_logs"]
    prev = logs[start]["prevHash"]
    for e in logs[start:]:
        fields = [prev, e["id"], e["timestamp"], e["actor"], e["role"], e["action"], e["target"], e["status"], e["detail"]]
        if e.get("v") != 2 or e["prevHash"] != prev or e["hash"] != hashlib.sha256(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "backslashreplace")).hexdigest():
            return False
        prev = e["hash"]
    return db["meta"].get("auditAnchor") == audit_anchor(len(logs), prev)


def accounts_intact(db: dict[str, Any]) -> bool:
    """Mirror of accountsIntact in src/lib/db/accounts.ts: the list is the one the audit log last recorded."""
    for i in range(len(db["audit_logs"]) - 1, -1, -1):
        e = db["audit_logs"][i]
        m = re.search(r"Konten ([0-9a-f]{64})$", e["detail"]) if e["action"].startswith("ACCOUNT_") or e["action"] == "PASSWORD_CHANGED" else None
        if m:
            return m[1] == accounts_hash(db) and _unchanged_since(db, i)
    return not db.get("accounts")


def has_accounts(db: dict[str, Any], role: str) -> bool:
    return any(a["role"] == role for a in db.get("accounts", []))


def actor_for(db: dict[str, Any], token: str | None) -> dict[str, str]:
    """Mirror of actorFor in src/lib/db/auth.ts. A session ends by logout, a new password, a lock or a role change."""
    def shared(role: str) -> dict[str, str]:
        return {"email": next(u["email"] for u in db["users"] if u["role"] == role), "role": role}

    valid = verify_token(auth_secret(), token)
    if not valid or not token or sha256(token) in db["meta"].get("revokedTokens", {}) or not accounts_intact(db):
        return shared("L1")
    (role, email), issued = valid, int(token.split(".")[1]) - TOKEN_TTL_MS
    if email:
        a = find_account(db, email)
        return {"email": email, "role": role} if a and not a["disabled"] and a["role"] == role and issued >= a["since"] else shared("L1")
    ended = has_accounts(db, role) or issued < db["meta"].get("passwordMarks", {}).get(role, {}).get("since", 0)
    return shared("L1" if ended else role)


def authorize(db: dict[str, Any], token: str | None, need: str, action: str, target: str) -> dict[str, str]:
    a = actor_for(db, token)
    if ROLE_RANK[a["role"]] < ROLE_RANK[need]:
        append_denial(db, a["email"], a["role"], "ACCESS_DENIED", f"{action}:{target}", f"Erfordert {need}")
        raise ApiError(403, "FORBIDDEN", f"Dafür ist eine Anmeldung als {need} nötig.")
    return a


def check_role(token: str | None, need: str) -> None:
    db = read_db()
    actor = actor_for(db, token)
    if ROLE_RANK[actor["role"]] < ROLE_RANK[need]:
        raise ApiError(403, "FORBIDDEN", f"Dafür ist eine Anmeldung als {need} nötig.")


_DB_CACHE: dict[str, Any] = {"key": None, "db": None}


def cached_db() -> dict[str, Any]:
    """Read-only DB view for queries; re-parsed only when the file's mtime/size changed."""
    try:
        st = DB_PATH.stat()
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    if key is None or key != _DB_CACHE["key"]:
        _DB_CACHE.update(db=read_db(), key=key)
    return _DB_CACHE["db"]
