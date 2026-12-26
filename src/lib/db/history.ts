// SERVER ONLY. Versions that are no longer in force (data/history/<sha256 of the file>.json, written before the text leaves the
// live collection; mirrored in engine/history.py) and the withdrawal of a document. The audit entry names the hash of the file.
// Only L3 reads old versions: a document raised to a higher role would otherwise stay readable in its old version.
import crypto from "crypto";
import fs from "fs";
import path from "path";
import { ROLE_RANK, type AuditLog, type OldVersion, type Role } from "../mock-store";
import { appendAudit, liveHash, recordedLiveHash } from "./audit";
import { authorize } from "./auth";
import { transact } from "./store";
import { DATA_DIR, Db, R, fail, isFail, nowIso, sha256 } from "./types";

const HISTORY_DIR = path.join(DATA_DIR, "history");
const RECORDED = /; alte Fassung ([0-9a-f]{64}(?:, [0-9a-f]{64})*)(?:; Bestand [0-9a-f]{64})?$/; // at the end, after any free text; same in engine/history.py

/** Call before the live sections change. Returns the note for the audit entry ("" when nothing was in force). */
export function archive(db: Db, names: Iterable<string>, actor: string, replacedBy: string | null): string {
  const ids: string[] = [];
  for (const docName of [...new Set(names)].sort()) {
    const chunks = db.live_chunks.filter((c) => c.docName === docName).map((c) => ({ ...c, facts: undefined, factsVersion: undefined }));
    if (!chunks.length) continue;
    const text = JSON.stringify({ v: 1, docName, endedAt: nowIso(), endedBy: actor, cause: replacedBy ? "replaced" : "withdrawn", replacedBy, chunks }, null, 2);
    const id = sha256(text);
    const file = path.join(HISTORY_DIR, `${id}.json`);
    const tmp = `${file}.${crypto.randomBytes(4).toString("hex")}.tmp`;
    fs.mkdirSync(HISTORY_DIR, { recursive: true, mode: 0o700 });
    fs.writeFileSync(tmp, text, { mode: 0o600, flush: true }); // on disk before the database lets go of the text
    fs.renameSync(tmp, file);
    ids.push(id);
  }
  return ids.length ? `; alte Fassung ${ids.join(", ")}` : "";
}

/** Name and highest reading role of every document ever withdrawn, from the audit log (mirrored in engine/history.py). */
export const withdrawn = (db: Db): { docName: string; role: Role }[] =>
  db.audit_logs.flatMap((e) => {
    const m = e.action === "DOCUMENT_WITHDRAWN" ? /^\d+ Abschnitt\(e\) bis (L[123]) außer Kraft;/.exec(e.detail) : null;
    return m ? [{ docName: e.target, role: m[1] as Role }] : [];
  });

const recorded = (e: AuditLog): string[] =>
  e.action === "APPROVED_AND_MERGED" || e.action === "DOCUMENT_WITHDRAWN" ? RECORDED.exec(e.detail)?.[1].split(", ") ?? [] : [];

function read(id: string, e: AuditLog): OldVersion {
  try {
    const raw = fs.readFileSync(path.join(HISTORY_DIR, `${id}.json`));
    if (crypto.createHash("sha256").update(raw).digest("hex") === id) return { ...(JSON.parse(raw.toString("utf8")) as OldVersion), id, auditId: e.id, intact: true };
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== "ENOENT") throw err;
  }
  return { id, auditId: e.id, intact: false, docName: e.target, endedAt: e.timestamp, endedBy: e.actor, cause: e.action === "DOCUMENT_WITHDRAWN" ? "withdrawn" : "replaced", replacedBy: null, chunks: [] };
}

/** Without `id`: every old version (newest first) without its text; with `id`: that one with its text. */
export function history(token: string | null, id: string): Promise<R<{ versions: OldVersion[] }>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "history", id || "all");
    if (isFail(a)) return a;
    const known = db.audit_logs.flatMap((e) => recorded(e).map((x) => ({ id: x, e }))).reverse();
    if (!id) return { ok: true as const, versions: known.map((k) => ({ ...read(k.id, k.e), chunks: undefined })) };
    const hit = known.find((k) => k.id === id); // only ids from the audit log ever become a file name
    return hit ? { ok: true as const, versions: [read(hit.id, hit.e)] } : fail(404, "NOT_FOUND", "Fassung nicht gefunden.");
  });
}

/** Ends the validity of a document without a successor. Answers are composed from live_chunks only, so it is gone at once. */
export function withdrawDocument(token: string | null, docName: string, reason: string): Promise<R<{ docName: string; withdrawn: number }>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "withdraw", docName);
    if (isFail(a)) return a;
    const chunks = db.live_chunks.filter((c) => c.docName === docName);
    const role = chunks.reduce<Role>((r, c) => (ROLE_RANK[c.minRole] > ROLE_RANK[r] ? c.minRole : r), "L1");
    if (!chunks.length) return fail(404, "NOT_FOUND", "Dieses Dokument ist nicht in Kraft.");
    const note = reason.trim().slice(0, 500);
    if (note.length < 10) return fail(400, "BAD_REASON", "Eine Begründung (mind. 10 Zeichen) ist erforderlich.");
    const unchangedLive = recordedLiveHash(db) === liveHash(db); // else the mismatch stays visible, as at an approval
    const old = archive(db, [docName], a.email, null);
    db.live_chunks = db.live_chunks.filter((c) => c.docName !== docName);
    db.meta.liveVersion += 1;
    appendAudit(db, { actor: a.email, role: a.role, action: "DOCUMENT_WITHDRAWN", target: docName, status: "SUCCESS", detail: `${chunks.length} Abschnitt(e) bis ${role} außer Kraft; Begründung: ${note}${old}${unchangedLive ? `; Bestand ${liveHash(db)}` : ""}` });
    return { ok: true as const, docName, withdrawn: chunks.length };
  });
}
