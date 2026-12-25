// SERVER ONLY. Zero-touch connector: watched inbox folder (default data/inbox) → staging queue.
import { promises as fs } from "fs";
import path from "path";
import crypto from "crypto";
import { type Role, type SyncReport } from "../mock-store";
import { appendAudit } from "./audit";
import { authorize } from "./auth";
import { withdrawn } from "./history";
import { LOCAL_ENGINE } from "./search";
import { isStale, safeDocName, sameSeries, sameWords, stageInTx } from "./staging";
import { transact } from "./store";
import { CONNECTOR_AUTHOR, Actor, Db, R, isFail, DATA_DIR } from "./types";

/* ── Zero-touch connector: data/inbox/ → staging queue (mirrors engine/inbox.py → sync_watched_inbox) ── */

const INBOX_DIR = process.env.WATCHED_INBOX_DIR ?? path.join(DATA_DIR, "inbox"); // gitignored with data/
const INBOX_EXT = /\.(pdf|docx|md|txt)$/i;
const TEXT_EXT = /\.(md|txt)$/i;
const MAX_INBOX_BYTES = 10 * 1024 * 1024;
const CONNECTOR: Actor = { email: "auto-connector@watched_inbox", role: "L2" };

type IngestOutcome =
  | { kind: "staged"; file: string; diffId: string; conflicts: number; truncated?: string }
  | { kind: "skipped"; file: string; reason: string }
  | { kind: "failed"; file: string; error: string };

async function listInbox(): Promise<string[]> {
  const entries = await fs.readdir(INBOX_DIR, { withFileTypes: true }).catch(() => []);
  return entries.filter((e) => e.isFile() && !e.name.startsWith(".") && INBOX_EXT.test(e.name)).map((e) => e.name).sort();
}

// The file itself is the problem: remembered with its hash and audited once, tried again only after it changes
// (mirrors _remember_failed in engine/inbox.py).
function failedOnce(db: Db, file: string, digest: string, error: string): IngestOutcome {
  const known = db.meta.failedFiles?.[file];
  if (known?.sha256 === digest) return { kind: "failed", file, error: known.error };
  (db.meta.failedFiles ??= {})[file] = { sha256: digest, error };
  appendAudit(db, { actor: CONNECTOR.email, role: "SYSTEM", action: "INBOX_FAILED", target: file, status: "FAILED", detail: error });
  return { kind: "failed", file, error };
}

// L3 when the file name belongs to an L3 document (live, pending or withdrawn): its new version keeps that role
// (mirrors _inbox_role in engine/inbox.py).
function inboxRole(db: Db, docName: string): Role {
  const l3 = [...db.live_chunks.filter((c) => c.minRole === "L3"), ...db.staged_diffs.filter((d) => d.status === "pending" && d.hunks.some((h) => h.minRole === "L3")), ...withdrawn(db).filter((w) => w.role === "L3")];
  return l3.some((x) => sameSeries(x.docName, docName) || sameWords(x.docName, docName)) ? "L3" : CONNECTOR.role;
}

// One transaction per file: dedupe by hash / pending diff → stage → remember hash → audit.
function ingestInTx(db: Db, file: string, digest: string, text: string, trigger: string): IngestOutcome {
  const docName = safeDocName(file);
  // a draft from this folder that can no longer be approved is compared again; a rejected one does not come back by itself
  const waiting = db.staged_diffs.filter((d) => d.status === "pending" && d.docName === docName);
  const outdated = waiting.filter((d) => d.author === CONNECTOR_AUTHOR && isStale(db, d));
  if (!outdated.length && db.meta.ingestedFiles[file] === digest) return { kind: "skipped", file, reason: "unverändert seit dem letzten Sync" };
  if (waiting.length > outdated.length) return { kind: "skipped", file, reason: "bereits in der Staging-Queue" };
  const known = db.meta.failedFiles?.[file];
  if (known?.sha256 === digest) return { kind: "failed", file, error: known.error }; // same bytes fail the same way: not staged again

  const role = inboxRole(db, docName);
  const out = stageInTx(db, { ...CONNECTOR, role }, { docName, title: "", text, minRole: role, author: CONNECTOR_AUTHOR, trustedAuthor: true });
  if (outdated.length && (!isFail(out) || out.code === "NO_CHANGES")) {
    db.staged_diffs = db.staged_diffs.filter((d) => !outdated.includes(d));
    appendAudit(db, {
      actor: CONNECTOR.email, role: "SYSTEM", action: "STAGING_REFRESHED", target: docName, status: "SUCCESS",
      detail: `${outdated.map((d) => d.id).join(", ")} war mit einem überholten Stand verglichen, ${isFail(out) ? "die Datei entspricht jetzt dem gültigen Text" : `ersetzt durch ${out.diff.id}`}`,
    });
  }
  if (isFail(out) && out.code === "NO_CHANGES") {
    db.meta.ingestedFiles[file] = digest;
    return { kind: "skipped", file, reason: "identisch mit der Live-Version" };
  }
  if (isFail(out)) return out.status === 409 ? { kind: "failed", file, error: out.error } : failedOnce(db, file, digest, out.error); // a 409 may pass

  db.meta.ingestedFiles[file] = digest;
  appendAudit(db, {
    actor: CONNECTOR.email, role: "SYSTEM", action: "AUTO_CONNECTOR_SYNC", target: docName, status: "SUCCESS",
    detail: `${file} → ${out.diff.id} (SHA-256 ${digest.slice(0, 12)}…, ${out.diff.hunks.length} Abschnitt(e), ${out.diff.conflicts.length} Konflikt(e)) · Trigger: ${trigger}`,
  });
  const truncated = out.diff.conflicts.find((c) => c.kind === "truncated")?.quote;
  return { kind: "staged", file, diffId: out.diff.id, conflicts: out.diff.conflicts.length, ...(truncated ? { truncated } : {}) };
}

async function ingestInboxFile(file: string, trigger: string): Promise<IngestOutcome> {
  if (!TEXT_EXT.test(file)) return { kind: "failed", file, error: "PDF/DOCX-Parsing benötigt das Python-Backend." };
  const full = path.join(INBOX_DIR, file);
  const size = (await fs.stat(full)).size;
  if (size > MAX_INBOX_BYTES) return transact((db) => failedOnce(db, file, `size:${size}`, "Datei größer als 10 MB.")); // not read
  const data = await fs.readFile(full);
  const digest = crypto.createHash("sha256").update(data).digest("hex");
  const text = data.toString("utf8").replace(/^\uFEFF/, "");
  return transact((db) => ingestInTx(db, file, digest, text, trigger));
}

export async function syncWatchedInbox(token: string | null): Promise<R<{ report: SyncReport }>> {
  const actor = await transact((db) => authorize(db, token, "L2", "sync_inbox", "watched_inbox"));
  if (isFail(actor)) return actor;

  const files = await listInbox();
  const report: SyncReport = { inbox: "data/inbox", scanned: files.length, staged: [], skipped: [], failed: [], engineMode: LOCAL_ENGINE };
  for (const file of files) {
    const out = await ingestInboxFile(file, `${actor.email} (${actor.role})`).catch((e): IngestOutcome => {
      console.error("[watched_inbox]", file, e);
      return { kind: "failed", file, error: "Datei konnte nicht verarbeitet werden." };
    });
    if (out.kind === "staged") report.staged.push({ file, diffId: out.diffId, conflicts: out.conflicts, ...(out.truncated ? { truncated: out.truncated } : {}) });
    if (out.kind === "skipped") report.skipped.push({ file, reason: out.reason });
    if (out.kind === "failed") report.failed.push({ file, error: out.error });
  }
  return { ok: true as const, report };
}
