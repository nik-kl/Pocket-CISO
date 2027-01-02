// SERVER ONLY. Approved answers: the CISO answers an open question once, with its source; whoever asks exactly that question and may
// read the answer gets it at once, without search or model. It stops being shown when anything in a source document changes.
import { ROLE_RANK, questionKey, type ApprovedAnswer, type ApprovedAnswerView, type LiveChunk, type QueryResult, type Role, type StagedDiff } from "../mock-store";
import { answerSeal, appendAudit, recordedSeals } from "./audit";
import { actorFor, authorize } from "./auth";
import { approver, sameTopic, withoutInjection, wordKeys } from "./search";
import { ensureDb, transact } from "./store";
import { canRead, closeTicket } from "./tickets";
import { Actor, Db, R, fail, isFail, nowIso, sha256 } from "./types";

const MAX_QUESTIONS = 20;
const MAX_ANSWER = 2000;
const MAX_SOURCES = 5;

// The whole document, not only the cited section: an exception may be added in another one.
const baseOf = (db: Db, docs: string[]) =>
  sha256(JSON.stringify(db.live_chunks.filter((c) => docs.includes(c.docName)).sort((x, y) => (x.id < y.id ? -1 : 1)).map((c) => [c.id, c.docName, c.section, c.minRole, c.content, c.instr ?? null])));

const stateOf = (db: Db, a: ApprovedAnswer, seals: Map<string, string>): ApprovedAnswerView["state"] =>
  a.endedAt ? "ended" : seals.get(a.id) === answerSeal(a) && a.base === baseOf(db, a.sources.map((s) => s.docName)) ? "valid" : "stale";

/** The answers this role gets now. */
export function approvedFor(db: Db, role: Role, among = db.approved_answers ?? []): ApprovedAnswer[] {
  const readable = among.filter((a) => canRead(role, a.minRole));
  if (!readable.length) return [];
  const seals = recordedSeals(db);
  return readable.filter((a) => stateOf(db, a, seals) === "valid");
}

/** Everything for L3, ended ones included. */
export function answerList(db: Db): ApprovedAnswerView[] {
  const seals = recordedSeals(db);
  return (db.approved_answers ?? []).map(({ base: _base, seal: _seal, ...a }, i) => ({ ...a, state: stateOf(db, db.approved_answers![i], seals) }));
}

/** The answers in force a waiting draft may contradict, with its sections that say so. Not those that end by themselves, as the draft replaces their source. */
export function touchedAnswers(draft: StagedDiff, valid: ApprovedAnswer[]): NonNullable<StagedDiff["touchedAnswers"]> {
  if (!valid.length) return [];
  const sections = draft.hunks.map((h) => ({ id: h.id, keys: wordKeys(`${draft.docName} ${h.section} ${h.newContent}`) }));
  return valid.filter((a) => !a.sources.some((s) => s.docName === draft.replacesDoc)).flatMap((a) => {
    const topics = a.questions.map(sameTopic);
    const conflicts = draft.conflicts.filter((c) => a.sources.some((s) => s.chunkId === c.chunkId));
    const hunkIds = sections.filter((h) => conflicts.some((c) => c.hunkId === h.id) || topics.some((t) => t(h.keys))).map((h) => h.id);
    return hunkIds.length || conflicts.length ? [{ id: a.id, hunkIds }] : [];
  });
}

export async function approvedAnswer(token: string | null, question: string): Promise<QueryResult | null> {
  const db = await ensureDb();
  const key = questionKey(question);
  const same = (db.approved_answers ?? []).filter((a) => !a.endedAt && a.questions.some((q) => questionKey(q) === key));
  if (!same.length) return null;
  const { role } = actorFor(db, token);
  const hit = approvedFor(db, role, same)[0];
  if (!hit) return null; // like any other question: the reply does not tell that there is an answer for a higher role
  const cited = hit.sources.map((s) => db.live_chunks.find((c) => c.id === s.chunkId)!); // there, as the hash of their documents is unchanged
  return {
    kind: "answer", requiredRole: null, approved: { by: approver(role, hit.approvedBy), at: hit.approvedAt },
    segments: [{ type: "text", text: hit.answer }, ...cited.map((c) => ({ type: "cite" as const, chunkId: c.id }))],
    citations: Object.fromEntries(cited.map((c) => [c.id, { ...c, content: withoutInjection(c.content, c.instr), instr: undefined, approvedBy: approver(role, c.approvedBy) }])),
    trace: { original: question, rewrite: "", rbacFilter: `min_role <= ${role}`, searched: 0, total: db.live_chunks.length, nliVerified: false, verification: "none", temperature: 0, confidence: 0, engineMode: "Freigegebene Antwort", answerBy: "ciso" },
  };
}

function end(db: Db, a: Actor, old: ApprovedAnswer, detail: string) {
  old.endedAt = nowIso();
  old.endedBy = a.email;
  appendAudit(db, { actor: a.email, role: a.role, action: "ANSWER_ENDED", target: old.id, status: "SUCCESS", detail });
}

const strings = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

/** `replaces`: the answer this one takes the place of; `ticketId`: the question it settles; `sources`: id and hash of the sections as the CISO saw them. */
export function approveAnswer(token: string | null, body: Record<string, unknown>): Promise<R<{ id: string }>> {
  return transact((db) => {
    const text = (k: string) => (typeof body[k] === "string" ? (body[k] as string).trim() : "");
    const a = authorize(db, token, "L3", "approve_answer", text("replaces") || text("ticketId") || "new");
    if (isFail(a)) return a;

    const questions = [...new Map(strings(body.questions).map((q) => q.replace(/\s+/g, " ").trim()).filter(Boolean).map((q) => [questionKey(q), q])).values()];
    if (!questions.length || questions.length > MAX_QUESTIONS || questions.some((q) => questionKey(q).length < 3 || q.length > 500))
      return fail(400, "BAD_QUESTION", `Bitte 1 bis ${MAX_QUESTIONS} Fragen angeben, jede mit 3 bis 500 Zeichen.`);
    const answer = text("answer");
    if (answer.length < 3 || answer.length > MAX_ANSWER) return fail(400, "BAD_ANSWER", `Die Antwort muss zwischen 3 und ${MAX_ANSWER} Zeichen lang sein.`);
    const minRole = text("minRole") as Role;
    if (!Object.hasOwn(ROLE_RANK, minRole)) return fail(400, "BAD_ROLE", "Unbekannte Leserolle.");

    const given = Array.isArray(body.sources) ? (body.sources as { id?: unknown; sha256?: unknown }[]) : [];
    if (!given.length || given.length > MAX_SOURCES) return fail(400, "NO_SOURCE", `Bitte 1 bis ${MAX_SOURCES} Quellen auswählen.`);
    const cited: LiveChunk[] = [];
    for (const s of given) {
      const c = db.live_chunks.find((x) => x.id === s?.id);
      if (!c || sha256(`${c.docName}|${c.section}|${c.content}`) !== s.sha256) return fail(409, "SOURCE_CHANGED", "Eine Quelle hat sich inzwischen geändert. Bitte die Quellen neu auswählen.");
      if (!cited.includes(c)) cited.push(c);
    }
    if (!canRead(minRole, ...cited.map((c) => c.minRole))) return fail(400, "ROLE_TOO_LOW", "Eine Quelle ist erst für eine höhere Rolle lesbar. Die Antwort braucht mindestens dieselbe Leserolle.");

    const all = (db.approved_answers ??= []);
    const old = text("replaces") ? all.find((x) => x.id === text("replaces") && !x.endedAt) : undefined;
    if (text("replaces") && !old) return fail(409, "ANSWER_ENDED", "Diese Antwort gilt nicht mehr. Bitte die Seite neu laden.");
    const keys = new Set(questions.map(questionKey));
    const taken = all.find((x) => x !== old && !x.endedAt && x.questions.some((q) => keys.has(questionKey(q))));
    if (taken) return fail(409, "QUESTION_TAKEN", `Eine dieser Fragen hat schon eine Antwort (${taken.id}). Bitte dort ändern.`);
    const ticket = text("ticketId") ? db.tickets.find((t) => t.id === text("ticketId") && t.type === "KNOWLEDGE_GAP" && t.status === "open") : undefined;
    if (text("ticketId") && !ticket) return fail(409, "ALREADY_RESOLVED", "Die Aufgabe ist nicht mehr offen. Bitte die Seite neu laden.");

    const entry = {
      id: `ANT-${String(all.length + 1).padStart(4, "0")}`, questions, answer, minRole,
      sources: cited.map((c) => ({ chunkId: c.id, docName: c.docName, section: c.section })),
      base: baseOf(db, cited.map((c) => c.docName)), approvedAt: nowIso(), approvedBy: a.email,
    };
    if (old) {
      end(db, a, old, `Ersetzt durch ${entry.id}`);
      for (const t of db.tickets) if (t.answerId === old.id) t.answerId = entry.id;
    }
    const seal = answerSeal(entry);
    all.push({ ...entry, seal });
    // L2 reads the log: neither question nor source is named
    appendAudit(db, { actor: a.email, role: a.role, action: "ANSWER_APPROVED", target: entry.id, status: "SUCCESS", detail: `Lesbar ab ${minRole}, ${cited.length} Quelle(n); Siegel ${seal}` });
    if (ticket) {
      ticket.answerId = entry.id;
      closeTicket(db, a, ticket, `Mit freigegebener Antwort ${entry.id} beantwortet`, text("reply"));
    }
    return { ok: true as const, id: entry.id };
  });
}

export function endAnswer(token: string | null, id: string, reason: string): Promise<R<object>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "end_answer", id);
    if (isFail(a)) return a;
    const old = db.approved_answers?.find((x) => x.id === id && !x.endedAt);
    if (!old) return fail(404, "NOT_FOUND", "Diese Antwort gilt nicht mehr. Bitte die Seite neu laden.");
    const note = reason.trim().slice(0, 500);
    if (note.length < 3) return fail(400, "BAD_REASON", "Begründung erforderlich (mind. 3 Zeichen).");
    end(db, a, old, note);
    return { ok: true as const };
  });
}
