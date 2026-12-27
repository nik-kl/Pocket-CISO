// SERVER ONLY. Hash-chained audit log (v2 JSON hashing, legacy verification) with the HMAC head anchor.
import crypto from "crypto";
import { type ApprovedAnswer, type AuditLog, type AuditStatus } from "../mock-store";
import { authSecret } from "./credentials";
import { COLLECTION, Db, GENESIS, nowIso, sha256 } from "./types";

/* ───────────────────────── Audit trail (hash chain) ───────────────────────── */

// v2 hashes a JSON array (field boundaries are unambiguous even if a note contains "|"); entries without `v` keep the legacy "|" join.
const hashEntry = (e: AuditLog) => {
  const fields = [e.prevHash, e.id, e.timestamp, e.actor, e.role, e.action, e.target, e.status, e.detail];
  return sha256(e.v === 2 ? JSON.stringify(fields) : fields.join("|"));
};

export const anchorOf = (count: number, head: string) => crypto.createHmac("sha256", authSecret()).update(`audit-anchor|${count}|${head}`).digest("hex");

export function appendAudit(
  db: Db,
  e: { actor: string; role: AuditLog["role"]; action: string; target: string; status: AuditStatus; detail?: string },
  timestamp?: string
): AuditLog {
  // The head anchor is re-signed only if it matched the head before (a fresh, empty log excepted); a cut or rewritten
  // log stays visible: one ANCHOR_BROKEN entry, the anchor is left as it is (mirrors append_audit in engine/store.py).
  const intact = db.meta.auditAnchor === anchorOf(db.audit_logs.length, db.audit_logs.at(-1)?.hash ?? GENESIS) || (!db.audit_logs.length && !db.meta.auditAnchor && db.meta.nextAudit === 1);
  if (!intact && !db.meta.anchorBroken) {
    db.meta.anchorBroken = nowIso();
    appendAudit(db, { actor: "system@pocket-ciso", role: "SYSTEM", action: "ANCHOR_BROKEN", target: "audit_logs", status: "FAILED", detail: `Anker passt nicht zum Kettenkopf (${db.audit_logs.length} Einträge): nicht neu signiert` });
  }
  const entry: AuditLog = {
    id: `AUD-${String(db.meta.nextAudit++).padStart(4, "0")}`,
    timestamp: timestamp ?? nowIso(),
    actor: e.actor, role: e.role, action: e.action, target: e.target, status: e.status, detail: e.detail ?? "",
    prevHash: db.audit_logs.at(-1)?.hash ?? GENESIS, hash: "", v: 2,
  };
  entry.hash = hashEntry(entry);
  db.audit_logs.push(entry);
  if (intact) db.meta.auditAnchor = anchorOf(db.audit_logs.length, entry.hash);
  return entry;
}

// Everything a reader or the role filter relies on; byte-identical to live_hash in engine/store.py.
export const liveHash = (db: Db): string =>
  sha256(JSON.stringify([...db.live_chunks].sort((x, y) => (x.id < y.id ? -1 : 1)).map((c) => [c.id, c.docName, c.section, c.minRole, c.content, c.updatedAt, c.approvedBy ?? null, c.instr ?? null])));

// The live texts as the audit chain last recorded them (baseline or approval).
export function recordedLiveHash(db: Db): string | null {
  for (let i = db.audit_logs.length - 1; i >= 0; i--) {
    const e = db.audit_logs[i];
    const m = ["APPROVED_AND_MERGED", "DOCUMENT_WITHDRAWN", "LIVE_BASELINE"].includes(e.action) ? /Bestand ([0-9a-f]{64})$/.exec(e.detail) : null;
    if (m) return m[1];
  }
  return null;
}

export const recordLiveBaseline = (db: Db) =>
  void appendAudit(db, { actor: "system@pocket-ciso", role: "SYSTEM", action: "LIVE_BASELINE", target: COLLECTION, status: "INFO", detail: `${db.live_chunks.length} Abschnitte erstmals festgehalten; Bestand ${liveHash(db)}` });

// Keyed, so that the log (L2) gives no way to test guesses about an answer for L3.
export const answerSeal = (a: Omit<ApprovedAnswer, "seal">) =>
  crypto.createHmac("sha256", authSecret()).update(`answer|${JSON.stringify([a.id, a.questions, a.answer, a.minRole, a.sources.map((s) => [s.chunkId, s.docName, s.section]), a.base, a.approvedAt, a.approvedBy])}`).digest("hex");

/** Approved answers in force as the audit log recorded them: id → seal. */
export function recordedSeals(db: Db): Map<string, string> {
  const seals = new Map<string, string>();
  for (const e of db.audit_logs) {
    if (e.action === "ANSWER_APPROVED") seals.set(e.target, /Siegel ([0-9a-f]{64})$/.exec(e.detail)?.[1] ?? "");
    if (e.action === "ANSWER_ENDED") seals.delete(e.target);
  }
  return seals;
}

function answersIntact(db: Db): boolean {
  const seals = recordedSeals(db);
  const open = (db.approved_answers ?? []).filter((a) => !a.endedAt);
  return open.length === seals.size && open.every((a) => seals.get(a.id) === answerSeal(a));
}

export function verifyChain(logs: AuditLog[], start = GENESIS) {
  let prev = start;
  for (const l of logs) {
    if (l.prevHash !== prev || l.hash !== hashEntry(l)) return { valid: false, entries: logs.length, brokenAt: l.id };
    prev = l.hash;
  }
  return { valid: true, entries: logs.length, brokenAt: null as string | null };
}

// Chain links + head anchor (a deleted tail or a rewritten chain without the secret fails the anchor).
export function verifyAudit(db: Db) {
  const chain = verifyChain(db.audit_logs);
  if (!chain.valid) return chain;
  const head = db.audit_logs.at(-1)?.hash ?? GENESIS;
  const gapless = db.meta.nextAudit === db.audit_logs.length + 1; // numbers are consecutive from 1
  if (!gapless || db.meta.auditAnchor !== anchorOf(db.audit_logs.length, head)) return { valid: false, entries: chain.entries, brokenAt: "ANCHOR" as string | null };
  if (recordedLiveHash(db) !== liveHash(db)) return { valid: false, entries: chain.entries, brokenAt: "RICHTLINIENTEXTE" as string | null };
  if (!answersIntact(db)) return { valid: false, entries: chain.entries, brokenAt: "FREIGEGEBENE ANTWORTEN" as string | null };
  return chain;
}
