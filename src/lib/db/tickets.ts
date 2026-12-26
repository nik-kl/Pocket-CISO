// SERVER ONLY. CISO-office tickets: fallback tickets, sync tickets for conflicts, resolution.
import crypto from "crypto";
import { ROLE_RANK, type Role, type Ticket, type TicketReply } from "../mock-store";
import { approvedFor } from "./answers";
import { appendAudit } from "./audit";
import { actorFor, authorize } from "./auth";
import { transact } from "./store";
import { Actor, Db, R, fail, isFail, nowIso, sha256 } from "./types";

/* ───────────────────────── Tickets ───────────────────────── */

export const canRead = (role: Role, ...needs: (Role | null | undefined)[]) => needs.every((r) => !r || ROLE_RANK[r] <= ROLE_RANK[role]);

// A sync ticket names its target document and clause, a reported answer its sources: only for roles that may read them.
export const canSeeTicket = (db: Db, role: Role, t: Ticket) =>
  role === "L3" || (canRead(role, t.minRole) && (!t.targetDoc || db.live_chunks.some((c) => c.docName === t.targetDoc && canRead(role, c.minRole))));

const SLA_DAYS: Record<Ticket["type"], number> = { POLICY_SYNC: 5, KNOWLEDGE_GAP: 2 };

function newTicket(db: Db, t: Omit<Ticket, "id" | "createdAt" | "status" | "system" | "queue" | "sha256" | "slaDue">): Ticket {
  const id = `CISO-${db.meta.nextTicket++}`;
  const createdAt = nowIso();
  const ticket: Ticket = {
    ...t, id, system: "intern", queue: "CISO-Office", createdAt, status: "open",
    sha256: sha256([id, t.type, t.title, t.description, t.targetDoc ?? "", createdAt].join("|")),
    slaDue: new Date(Date.now() + SLA_DAYS[t.type] * 86_400_000).toISOString(),
  };
  db.tickets.push(ticket);
  return ticket;
}

// Closed loop: an L2/L3 user confirms the remediation → ticket resolved, linked staging conflicts marked as addressed.
export function resolveTicket(token: string | null, ticketId: string, resolutionNote: string, reply = ""): Promise<R<{ ticket: Ticket; conflictsUpdated: number }>> {
  return transact((db) => {
    const a = authorize(db, token, "L2", "resolve_ticket", ticketId);
    if (isFail(a)) return a;
    const ticket = db.tickets.find((t) => t.id === ticketId);
    if (!ticket || !canSeeTicket(db, a.role, ticket)) return fail(404, "NOT_FOUND", "Aufgabe nicht gefunden.");
    if (ticket.status === "resolved") return fail(409, "ALREADY_RESOLVED", "Die Aufgabe ist bereits erledigt.");
    const note = String(resolutionNote ?? "").trim().slice(0, 500);
    if (note.length < 3) return fail(400, "BAD_NOTE", "Lösungsnotiz erforderlich (mind. 3 Zeichen).");

    return { ok: true as const, ticket, conflictsUpdated: closeTicket(db, a, ticket, note, reply) };
  });
}

/** Returns the number of conflicts that count as handled with it. */
export function closeTicket(db: Db, a: Actor, ticket: Ticket, note: string, reply: string): number {
  ticket.status = "resolved";
  ticket.resolvedAt = nowIso();
  ticket.resolvedBy = a.email;
  ticket.resolutionNote = note;
  const answer = ticket.receipts ? String(reply ?? "").trim().slice(0, 500) : "";
  if (answer) ticket.reply = answer;
  const linked = db.staged_diffs.flatMap((d) => d.conflicts).filter((c) => c.ticketId === ticket.id);
  for (const c of linked) {
    c.status = "ticket";
    c.ticketResolved = true;
  }
  appendAudit(db, { actor: a.email, role: a.role, action: "TICKET_RESOLVED", target: ticket.id, status: "SUCCESS", detail: `${note}${linked.length ? ` · ${linked.length} Konflikt(e) als erledigt markiert` : ""}${answer ? ` · Rückmeldung: „${answer}“` : ""}` });
  return linked.length;
}

const MAX_RECEIPTS = 50; // per ticket: one for everybody who asked the same
const MAX_OPEN_L1_TICKETS = 100; // L1 has no login by design, so open tickets from it are capped instead

// `sources`: the sections a reported answer cites. The text of the answer is not kept: it comes from the client and may quote what L2 must not read.
export function createTicket(token: string | null, question: string, reason: string, sources: unknown = []): Promise<R<{ ticket: Ticket; receipt?: string }>> {
  return transact((db) => {
    const q = typeof question === "string" ? question.trim().slice(0, 500) : "";
    if (q.length < 3) return fail(400, "BAD_QUESTION", "Frage fehlt.");
    const a = actorFor(db, token);
    const wrong = reason === "WRONG_ANSWER";
    const cited = wrong && Array.isArray(sources) ? db.live_chunks.filter((c) => sources.includes(c.id) && canRead(a.role, c.minRole)).slice(0, 10) : [];
    const title = `${wrong ? "Antwort prüfen" : "Richtlinien-Anfrage"}: ${q.slice(0, 80)}`;
    const duplicate = db.tickets.find((t) => t.type === "KNOWLEDGE_GAP" && t.title === title && t.status === "open" && t.createdBy === a.email && t.description.endsWith(`„${q}“`));
    // only without login: L2 and L3 find their question under "Bestand & Audit", and a receipt would show it in this browser after they logged out
    const receipt = a.role === "L1" ? crypto.randomUUID() : undefined;
    if (duplicate) {
      if (receipt) duplicate.receipts = [...(duplicate.receipts ?? []), sha256(receipt)].slice(-MAX_RECEIPTS);
      return { ok: true as const, ticket: duplicate, receipt };
    }
    if (a.role === "L1" && db.tickets.filter((t) => t.status === "open" && t.createdBy === a.email).length >= MAX_OPEN_L1_TICKETS)
      return fail(429, "TICKET_LIMIT", "Zu viele offene Anfragen. Bitte das CISO-Office kontaktieren.");
    const ticket = newTicket(db, {
      type: "KNOWLEDGE_GAP", title, targetDoc: null, ref: null, createdBy: a.email, ...(receipt ? { receipts: [sha256(receipt)] } : {}),
      ...(cited.length ? { minRole: cited.reduce<Role>((r, c) => (canRead(r, c.minRole) ? r : c.minRole), "L1") } : {}),
      description: `${wrong ? `Als falsch gemeldete Antwort. Quellen: ${cited.map((c) => `${c.docName} ${c.section}`).join("; ") || "keine"}.` : reason === "RBAC" ? "Für die Leserolle gesperrt." : "Keine bestätigte Antwort gefunden."} Frage: „${q}“`,
    });
    appendAudit(db, { actor: a.email, role: a.role, action: "TICKET_CREATED", target: ticket.id, status: "SUCCESS", detail: wrong ? "Antwort als falsch gemeldet" : "Knowledge-Gap an CISO-Office" });
    return { ok: true as const, ticket, receipt };
  });
}

// L1 has no login, so the ticket number alone (counted up) must not open anything: only the random receipt does.
export function ticketReplies(receipts: unknown): Promise<R<{ replies: TicketReply[] }>> {
  const asked = new Map((Array.isArray(receipts) ? receipts : []).filter((r): r is string => typeof r === "string").slice(0, 20).map((r) => [sha256(r), r]));
  return transact((db) => {
    const answers = approvedFor(db, "L1"); // the receipt proves no role
    return {
      ok: true as const,
      replies: db.tickets.flatMap((t) => {
        const own = (t.receipts ?? []).flatMap((h) => asked.get(h) ?? []);
        const ask = t.answerId && answers.find((x) => x.id === t.answerId)?.questions[0];
        return own.length ? [{ receipts: own, id: t.id, title: t.title, status: t.status, reply: t.reply ?? null, ...(ask ? { ask } : {}) }] : [];
      }),
    };
  });
}

export function createSyncTicket(token: string | null, diffId: string, conflictId: string): Promise<R<{ ticket: Ticket }>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "create_sync_ticket", diffId);
    if (isFail(a)) return a;
    const diff = db.staged_diffs.find((d) => d.id === diffId && d.status === "pending");
    const conflict = diff?.conflicts.find((c) => c.id === conflictId);
    if (!diff || !conflict) return fail(404, "NOT_FOUND", "Entwurf oder Konflikt nicht gefunden.");
    if (conflict.status === "ticket") return fail(409, "ALREADY_ADDRESSED", "Für diesen Konflikt gibt es schon eine Aufgabe.");
    const ticket = newTicket(db, {
      type: "POLICY_SYNC", title: `Dokument anpassen: ${conflict.docName}`, targetDoc: conflict.docName, ...(conflict.minRole ? { minRole: conflict.minRole } : {}), ref: diff.id, createdBy: a.email,
      description: `${diff.docName} (Staging) widerspricht ${conflict.docName} ${conflict.section}. Bitte das Dokument an die neue Regelung anpassen.`, // no quote: tickets are shown to L2, the clause may be L3-only
    });
    conflict.status = "ticket";
    conflict.ticketId = ticket.id;
    appendAudit(db, { actor: a.email, role: a.role, action: "SYNC_TICKET_CREATED", target: ticket.id, status: "SUCCESS", detail: `Konflikt mit dem Entwurf ${diff.docName}` }); // L2 reads the log and may not know the other document
    return { ok: true as const, ticket };
  });
}

// The only decision on a draft taken here: nothing goes live. Everything else about drafts is the Python engine's (engine/staging.py).
export function rejectDiff(token: string | null, diffId: string, reason: string): Promise<R<object>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "reject", diffId);
    if (isFail(a)) return a;
    const diff = db.staged_diffs.find((d) => d.id === diffId && d.status === "pending");
    if (!diff) return fail(404, "NOT_FOUND", "Dieser Entwurf wartet nicht mehr auf Freigabe. Bitte die Seite neu laden.");
    const note = String(reason ?? "").trim().slice(0, 500);
    if (note.length < 3) return fail(400, "BAD_REASON", "Begründung erforderlich.");
    diff.status = "rejected";
    diff.decidedAt = nowIso();
    diff.decidedBy = a.email;
    diff.decisionNote = note;
    appendAudit(db, { actor: a.email, role: a.role, action: "REJECTED", target: diff.docName, status: "SUCCESS", detail: note });
    return { ok: true as const };
  });
}
