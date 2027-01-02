// SERVER ONLY. Snapshot for the UI, audit export (NIS-2 / ISO 27001 evidence) and the demo reset.
import { ROLE_RANK, type AuditReport, type DiffHunk, type Snapshot, type StagedDiff } from "../mock-store";
import { hasAccounts } from "./accounts";
import { answerList, approvedFor, touchedAnswers } from "./answers";
import { appendAudit, verifyAudit } from "./audit";
import { actorFor, authorize } from "./auth";
import { lastReviews } from "./history";
import { approver } from "./search";
import { canRead, canSeeTicket } from "./tickets";
import { seedDb, transact } from "./store";
import { AUDIT_SNAPSHOT_LIMIT, COLLECTION, CONNECTOR_AUTHOR, DEMO_MODE, GENESIS, R, fail, isFail, nowIso, sha256 } from "./types";

/* ───────────────────────── Snapshot ───────────────────────── */

// a hunk also shows the text it replaces; older diffs do not name that text's role: L3 only
const oldRole = (h: DiffHunk) => (h.oldMinRole === undefined && h.oldChunkId ? "L3" : h.oldMinRole);
// nobody chose the L2 of a new document from the inbox: until the CISO decides, only L3 reads it
const undecided = (d: StagedDiff, h: DiffHunk) => d.author === CONNECTOR_AUTHOR && !h.oldMinRole && !h.oldChunkId;

const byL2 = (d: StagedDiff) => /^\S+ \(L2\)/.test(d.author); // from the verified session (stage_author_label in engine/staging.py)

// after a decision L2 sees the draft as it was submitted: missing sections or numbers would tell of hidden text
function asSubmitted(d: StagedDiff, hunks: DiffHunk[]): Partial<StagedDiff> {
  if (!d.ownBeside || !d.submitted) return d.submitterRole === "L3" ? { summary: `${hunks.length} Abschnitt(e) sichtbar` } : {};
  // the text of an L3 author may stay hidden since it replaces a hidden one: then nothing of it is shown
  const own = byL2(d);
  const sections = canRead("L2", d.submitted.minRole) && (own || (d.author !== CONNECTOR_AUTHOR && hunks.length === d.hunks.length)) ? d.submitted.sections : [];
  const first = d.submitted.sections.some((s) => /^§1(?!\S)/.test(s.section)) ? 0 : 1; // as in engine/staging.py
  return {
    hunks: sections.map((s) => ({ id: s.id, section: s.section.startsWith("§0 Vorbemerkung") ? `§${first} ${d.title.slice(0, 40)}` : s.section, minRole: d.submitted!.minRole, oldMinRole: null, oldChunkId: null, oldDocName: null, oldSection: null, oldContent: null, newContent: s.content })),
    removedChunkIds: [], replacesDoc: null, summary: `${sections.length} Abschnitt(e) eingereicht`,
  };
}

export function getSnapshot(token: string | null): Promise<Omit<Snapshot, "backend">> {
  return transact((db) => {
    const a = actorFor(db, token);
    const user = db.users.find((u) => u.role === a.role)!;
    const priv = ROLE_RANK[a.role] >= ROLE_RANK.L2;
    // text that is no longer in force is an old version: L3 only (history.ts), also where a waiting or rejected diff quotes it
    const inForce = new Map(db.live_chunks.map((c) => [c.id, c.minRole]));
    const readable = (id: string) => inForce.has(id) && canRead(a.role, inForce.get(id));
    // a version that only drops sections has no hunks: L3 decides on it, L2 sees it when it may read one of them
    const onlyRemoves = new Set(db.staged_diffs.filter((d) => !d.hunks.length && (a.role === "L3" ||
      d.removedChunkIds?.some(readable))).map((d) => d.id));
    const asked = a.role === "L3" ? db.denied_questions ?? [] : [];
    const names = new Set(db.live_chunks.map((c) => c.docName));
    const answers = approvedFor(db, a.role);
    const visibleDiffs = priv
      ? db.staged_diffs
        .filter((d) => a.role === "L3" || d.status !== "rejected" || byL2(d)) // L2 keeps its own rejected drafts, the others are L3's
        .map((d) => {
          const hunks = d.hunks.filter((h) => canRead(a.role, h.minRole, undecided(d, h) || (h.oldChunkId && !inForce.has(h.oldChunkId)) ? "L3" : oldRole(h)));
          const conflicts = d.conflicts.filter((c) => (c.kind ? !c.minRole || canRead(a.role, c.minRole) : canRead(a.role, c.minRole, inForce.get(c.chunkId) ?? "L3")))
            .map((c) => (hunks.some((h) => h.id === c.hunkId) ? c : { ...c, hunkId: undefined })); // a hidden section is not named
          if (a.role === "L3") return { ...d, hunks, conflicts, submitted: undefined, similarDocs: d.status === "pending" ? d.similarDocs?.filter((n) => names.has(n)) : undefined, touchedAnswers: d.status === "pending" ? touchedAnswers(d, answers) : undefined };
          // the base, the similar documents and what L3 decided and compared may tell of sections above the reader's role
          const removedChunkIds = (d.removedChunkIds ?? []).filter(readable);
          const replacesDoc = db.live_chunks.some((c) => c.docName === d.replacesDoc && canRead(a.role, c.minRole)) ? d.replacesDoc : null;
          return { ...d, hunks, conflicts, removedChunkIds, replacesDoc, ...(byL2(d) ? {} : { struckText: undefined, crossedText: undefined }), ...asSubmitted(d, hunks), base: undefined, baseDocs: undefined, submitted: undefined, similarDocs: undefined, replacement: undefined, ownBeside: undefined, submitterRole: undefined };
        })
        .filter((d) => d.hunks.length > 0 || (onlyRemoves.has(d.id) && (a.role === "L3" || !d.summary.endsWith("eingereicht"))))
      : null;
    const chunks = db.live_chunks.filter((c) => canRead(a.role, c.minRole)).map((c) => ({ ...c, approvedBy: approver(a.role, c.approvedBy) }));
    return {
      session: { role: a.role, email: a.email, clearance: user.clearance },
      personalLogin: (["L2", "L3"] as const).filter((r) => hasAccounts(db, r)),
      demo: DEMO_MODE,
      collection: COLLECTION,
      liveVersion: db.meta.liveVersion,
      pendingCount: db.staged_diffs.filter((d) => d.status === "pending").length,
      totalChunks: db.live_chunks.length,
      chunks,
      lastReviews: priv ? lastReviews(db, chunks) : null,
      diffs: visibleDiffs,
      audit: priv ? [...db.audit_logs.slice(-AUDIT_SNAPSHOT_LIMIT), ...asked].sort((x, y) => (x.timestamp < y.timestamp ? -1 : x.timestamp > y.timestamp ? 1 : 0)).slice(-AUDIT_SNAPSHOT_LIMIT) : null,
      auditTotal: priv ? db.audit_logs.length + asked.length : null,
      tickets: priv ? db.tickets.filter((t) => canSeeTicket(db, a.role, t)) : null,
      approvedAnswers: a.role === "L3" ? answerList(db) : null,
      answeredQuestions: answers.flatMap((x) => x.questions),
      integrity: priv ? verifyAudit(db) : null,
    };
  });
}

/* ── audit export (NIS-2 / ISO 27001 evidence) ── */

export function exportReport(token: string | null): Promise<R<{ report: AuditReport }>> {
  return transact((db) => {
    const a = authorize(db, token, "L2", "export_report", COLLECTION);
    if (isFail(a)) return a;
    appendAudit(db, { actor: a.email, role: a.role, action: "AUDIT_EXPORT", target: "NIS-2 Audit Report", status: "SUCCESS", detail: `${db.audit_logs.length} Einträge, ${db.live_chunks.length} aktive Policy-Chunks` });
    const chain = verifyAudit(db);
    // L2 gets what it may read anyway: the rest is counted only
    const readable = db.live_chunks.filter((c) => canRead(a.role, c.minRole));
    const omittedPolicies = db.live_chunks.length - readable.length;
    const tickets = db.tickets.filter((t) => canSeeTicket(db, a.role, t));
    const denied = a.role === "L3" && db.denied_questions?.length ? { deniedQuestions: db.denied_questions } : {};
    const activePolicies = [...readable]
      .sort((x, y) => x.docName.localeCompare(y.docName) || x.section.localeCompare(y.section))
      .map((c) => ({
        id: c.id, docName: c.docName, section: c.section, minRole: c.minRole,
        sha256: c.sha256, contentHash: sha256(`${c.docName}|${c.section}|${c.content}`),
        approvedAt: c.updatedAt, approvedBy: c.approvedBy ?? "unbekannt",
      }));
    const canonical = (value: unknown) => JSON.stringify(value);
    const policySetHash = sha256(canonical(activePolicies));
    const headHash = db.audit_logs.at(-1)?.hash ?? GENESIS;
    const schema = "pocket-ciso/nis2-audit-report/v1";
    const generatedAt = nowIso();
    const reportHash = sha256(canonical({
      schema, generatedAt, collection: COLLECTION, liveVersion: db.meta.liveVersion,
      chain, policySetHash, activePolicies, ...(omittedPolicies ? { omittedPolicies } : {}), auditLogs: db.audit_logs, ...denied, tickets,
    }));
    return {
      ok: true as const,
      report: {
        schema, generatedAt, generatedBy: { email: a.email, role: a.role }, collection: COLLECTION, liveVersion: db.meta.liveVersion,
        chain: { valid: chain.valid, entries: chain.entries, headHash, algorithm: "v2: sha256(JSON[prevHash,id,timestamp,actor,role,action,target,status,detail]) (Einträge ohne v: Legacy-\"|\"-Format) + HMAC-Anker über Anzahl|Head-Hash" },
        policySetHash, activePolicies, ...(omittedPolicies ? { omittedPolicies } : {}), auditLogs: db.audit_logs, ...denied, tickets, reportHash,
      },
    };
  });
}

// Demo helper (L3): wipes the DB back to the seed so the "v2 → v3" proof can be replayed. Resets the audit chain.
export function resetDemo(token: string | null): Promise<R<object>> {
  return transact((db) => {
    if (!DEMO_MODE) {
      return fail(403, "DISABLED_IN_PRODUCTION", "Demo-Reset ist außerhalb eines explizit aktivierten Demo-Modus deaktiviert.");
    }
    const a = authorize(db, token, "L3", "reset_demo", COLLECTION);
    if (isFail(a)) return a;
    const fresh = seedDb();
    appendAudit(fresh, { actor: a.email, role: a.role, action: "DEMO_RESET", target: COLLECTION, status: "INFO", detail: "Datenbank auf Seed-Zustand zurückgesetzt" });
    Object.assign(db, { accounts: undefined, denied_questions: undefined, approved_answers: undefined }, fresh);
    return { ok: true as const };
  });
}
