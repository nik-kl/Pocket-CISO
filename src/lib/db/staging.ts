// SERVER ONLY. Pipeline A (local, md/txt): document series, conflicts, staging, approval/merge and rejection.
import { ROLE_RANK, type StageStats, type Conflict, type DiffHunk, type LiveChunk, type Role, type StagedDiff, type Submitted } from "../mock-store";
import { appendAudit, liveHash, recordedLiveHash } from "./audit";
import { actorFor, authorize } from "./auth";
import { chunkDocument, splitSentences } from "./chunk";
import { archive, withdrawn } from "./history";
import { INSTRUCTION, LOCAL_ENGINE, STOP, norm, tokenize } from "./search";
import { transact } from "./store";
import { Actor, COLLECTION, CONNECTOR_AUTHOR, Db, R, fail, isFail, nowIso, sha256, uid } from "./types";

/* ───────────────────────── Pipeline A: staging, merge, reject ───────────────────────── */

function bumpVersion(name: string): string {
  const m = name.match(/^(.*_v)(\d+)(\.[A-Za-z0-9]+)$/);
  if (m) return `${m[1]}${Number(m[2]) + 1}${m[3]}`;
  const ext = name.match(/(\.[A-Za-z0-9]+)$/)?.[1] ?? "";
  return `${ext ? name.slice(0, -ext.length) : name}_v2${ext}`;
}

const contentTokens = (s: string) => new Set(tokenize(s).filter((t) => t.length >= 3 && !STOP.has(t) && !/^\d+$/.test(t)).map((t) => (t.length >= 7 ? t.slice(0, 7) : t)));
const numbersOf = (s: string) => new Set((s.match(/\d+(?:[.,]\d+)?/g) ?? []).map((n) => n.replace(",", ".")));

// Mirrors UNIT_RE / quantities() / _rule_conflict() in engine/search/facts.py + engine/staging.py: same unit + different value on the same topic.
const UNIT_RE = /(\d+(?:[.,]\d+)?)\s*(stunden|stunde|std|tagen|tage|tag|wochen|woche|monaten|monate|monat|jahren|jahre|jahr|minuten|minute|zeichen|sekunden|prozent|%|versuche|versuchen|mal)\b/gi;
const UNIT_LABEL: Record<string, string> = { stun: "Stunden", tage: "Tage", woch: "Wochen", mona: "Monate", jahr: "Jahre", minu: "Minuten", zeic: "Zeichen", seku: "Sekunden", proz: "%", vers: "Versuche", mal: "Mal" };

function quantities(text: string): Map<string, Set<string>> {
  const out = new Map<string, Set<string>>();
  for (const m of text.matchAll(UNIT_RE)) {
    const u = norm(m[2]);
    const key = u.startsWith("std") ? "stun" : u === "%" || u === "prozent" ? "proz" : u.slice(0, 4);
    out.set(key, (out.get(key) ?? new Set()).add(m[1].replace(",", ".")));
  }
  return out;
}

const minus = (x: Set<string>, y: Set<string>) => [...x].filter((v) => !y.has(v));

function ruleConflict(mine: string, theirs: string, overlap: number): { severity: "high" | "medium"; explanation: string } | null {
  const qa = quantities(mine);
  const qb = quantities(theirs);
  const diffs = [...qa.keys()].filter((u) => qb.has(u)).map((u) => [u, minus(qa.get(u)!, qb.get(u)!), minus(qb.get(u)!, qa.get(u)!)] as const).filter(([, x, y]) => x.length && y.length);
  if (overlap >= 0.25 && diffs.length) {
    const text = diffs.map(([u, x, y]) => `neu ${x.sort().join(", ")} ${UNIT_LABEL[u] ?? u} ↔ bestehend ${y.sort().join(", ")} ${UNIT_LABEL[u] ?? u}`).join("; ");
    return { severity: overlap >= 0.5 ? "high" : "medium", explanation: `Abweichende Werte: ${text}.` };
  }
  if (overlap >= 0.34 && !qa.size && !qb.size) { // no units on either side: generic number mismatch
    const na = numbersOf(mine);
    const nb = numbersOf(theirs);
    const x = minus(na, nb);
    const y = minus(nb, na);
    if (x.length && y.length) return { severity: "medium", explanation: `Abweichende Werte: neu ${x.sort().join(", ")} ↔ bestehend ${y.sort().join(", ")}.` };
  }
  return null;
}

// Rule-based contradiction check against live chunks the actor may see (no vectors in this engine; "similarity" is the raw topical token overlap).
function detectConflicts(db: Db, text: string, ignoreChunkIds: string[], ignoreDocs: Set<string>, maxRank: number): Conflict[] {
  const mine = contentTokens(text);
  const out: Conflict[] = [];
  if (!numbersOf(text).size) return out;
  for (const c of db.live_chunks) {
    if (ROLE_RANK[c.minRole] > maxRank || ignoreChunkIds.includes(c.id) || ignoreDocs.has(c.docName)) continue;
    const overlap = overlapOf(mine, contentTokens(c.content));
    const verdict = ruleConflict(text, c.content, overlap);
    if (!verdict) continue;
    out.push({
      id: uid("cf"), chunkId: c.id, docName: c.docName, section: c.section, minRole: c.minRole, quote: c.content,
      message: `Semantischer Konflikt erkannt: Dieses Update widerspricht ${c.docName} (${c.section.split(" ")[0]}). ${verdict.explanation}`,
      similarity: Math.min(0.99, Math.round(overlap * 100) / 100), severity: verdict.severity, status: "open", ticketId: null, verifiedBy: "rules",
    });
  }
  return out;
}

const GENERIC_NAME_WORDS = new Set(["policy", "policies", "richtlinie", "richtlinien", "leitlinie", "guideline", "plan", "handbuch", "playbook", "runbook", "konzept", "standard", "dokument"]);

// Words of a file name without version, year and status; also those of names that say only "Handbuch" or "Policy" (mirrors name_words in engine/staging.py).
function nameWords(name: string): Set<string> {
  const stem = name.replace(/\.[A-Za-z0-9]{1,5}$/, "").toLowerCase();
  return new Set(stem.split(/[^a-z0-9äöüß]+/).filter((t) => t && !/^v?\d+(\.\d+)*$/.test(t) && !["final", "draft", "entwurf"].includes(t)));
}

const seriesTokens = (name: string) => new Set([...nameWords(name)].filter((t) => !GENERIC_NAME_WORDS.has(t)));


// Document status (mirrors engine/staging.py NOT_RELEASED / release_status): lifecycle values meaning "not released".
const NOT_RELEASED = /\b(?:entwurf|draft|vorabversion|vorabfassung|arbeitsversion|arbeitsfassung|preliminary|work in progress|wip|in abstimmung|zur abstimmung|in prufung|zur prufung|zur freigabe|zur kommentierung|in review|under review|for review|pending approval|nicht freigegeben|not approved|unapproved|not released)\b/;

function releaseStatus(docName: string, title: string, text: string): string | null {
  for (const [where, s] of [["Dateiname", docName.replace(/[_.\-]+/g, " ")], ["Titel", title]])
    if (NOT_RELEASED.test(norm(s))) return `${where}: ${s.trim().slice(0, 80)}`;
  for (const line of text.slice(0, 600).split("\n")) {
    const f = norm(line);
    if (NOT_RELEASED.test(f) && (f.split(/\s+/).filter(Boolean).length <= 8 || /\bstatus\b/.test(f))) return `Deckblatt: ${line.trim().slice(0, 80)}`;
  }
  return null;
}

export function sameSeries(a: string, b: string): boolean {
  const [x, y] = [nameWords(a), nameWords(b)];
  if (x.size === y.size && [...x].every((t) => y.has(t))) return true; // they differ in version, year or status only
  const sa = seriesTokens(a);
  const sb = seriesTokens(b);
  if (!sa.size || !sb.size) return false;
  const common = [...sa].filter((t) => sb.has(t)).length;
  if (common < Math.min(sa.size, sb.size)) return false; // each name has a word of its own: two documents (same as same_series in Python)
  return common / Math.max(sa.size, sb.size) >= 0.5;
}

const overlapOf = (a: Set<string>, b: Set<string>) => [...a].filter((t) => b.has(t)).length / Math.max(1, Math.min(a.size, b.size));

/** Documents in force that a new one may be a version of: a similar name, or half of the sections of one word for word in the
 *  other. Names and texts cannot tell ("Richtlinie_01", "Richtlinie_02"), so L3 is asked. Mirrors similar_docs in engine/staging.py. */
export function similarIn(live: LiveChunk[]): (diff: StagedDiff) => string[] {
  const docs = new Map<string, string[]>();
  for (const c of live) docs.set(c.docName, [...(docs.get(c.docName) ?? []), c.content.trim()]);
  return (diff) => {
    if (sameName(diff)) return [];
    const mine = (diff.submitted ? diff.submitted.sections.map((x) => x.content) : diff.hunks.map((h) => h.newContent)).map((t) => t.trim());
    return [...docs].filter(([name, theirs]) => {
      const [short, long] = theirs.length < mine.length ? [theirs, new Set(mine)] : [mine, new Set(theirs)];
      return sameSeries(name, diff.docName) || (short.length > 0 && 2 * short.filter((t) => long.has(t)).length >= short.length);
    }).map(([name]) => name).sort();
  };
}

/** An update under the same file name stands beside what its last version stood beside: nobody is asked. */
const sameName = (diff: StagedDiff) => diff.replacesDoc?.toLowerCase() === diff.docName.toLowerCase();

/** Similar documents L3 has not decided about. */
const undecided = (db: Db, diff: StagedDiff) => similarIn(db.live_chunks)(diff).filter((n) => n !== diff.replacesDoc && !diff.ownBeside?.includes(n));

// Every section counts, also one above the author's role; the ids are random, so the hash gives nothing away.
export const baseHash = (db: Db, docs: string[]) =>
  sha256(JSON.stringify(db.live_chunks.filter((c) => docs.includes(c.docName)).map((c) => [c.id, c.docName, c.section, c.minRole, c.content]).sort((x, y) => (x[0] < y[0] ? -1 : 1))));

/** Sections of two documents would stand under one name. */
const nameTaken = (db: Db, diff: StagedDiff) => db.live_chunks.some((c) => c.docName.toLowerCase() === diff.docName.toLowerCase() && c.docName !== diff.replacesDoc);

/* ── Pipeline A core: chunk → align to series → diff → conflicts ── */

// Unicode-aware (umlauts!) like Python's \w; names are NFC-normalised first because macOS hands out NFD file names.
// Same character rule as safe_doc_name in engine/ingest/parse.py: letters, digits, space . _ - & , ( ) — everything else → "_".
const DOC_NAME_RE = /^[\p{L}\p{N}_.\-&,() ]{3,120}$/u;
export const safeDocName = (name: string) => name.normalize("NFC").replace(/[^\p{L}\p{N}_.\-&,() ]/gu, "_").slice(0, 120).replace(/^(?!.*\.[A-Za-z0-9]{1,5}$)(.{0,116}).*$/, "$1.txt");

interface StageInput {
  docName: string;
  title: string;
  text: string;
  minRole: Role;
  author?: string;
  trustedAuthor?: boolean; // only the server-side connector may set the displayed author
  partial?: boolean; // pasted rule text updates single clauses: nothing is removed from the replaced document
  replaces?: string | null;
}

// The displayed author comes from the verified session; a client-supplied name is only shown as a claim.
function authorLabel(a: Actor, p: StageInput): string {
  const base = `${a.email} (${a.role})`;
  if (!p.author) return base.slice(0, 120);
  return (p.trustedAuthor ? p.author : `${base} · angegeben: ${p.author}`).slice(0, 120);
}

// A heading without its number, part and spelling: "§4 Erlaubt" = "7. ERLAUBT:", but not "§4 Verboten".
const headingWords = (section: string) => (norm(section.replace(/^§\S+\s*/, "").replace(/\s*\(Teil \d+\)$/, "")).match(/[\p{L}\p{N}\p{S}]+/gu) ?? []).join(" ");
// The words alone: a full stop that became a semicolon does not hide a sentence. Without the label of a table row and the number of a section.
const wordsOf = (text: string): string[] => text.replace(/Tabelle \[.*?\]: |^§\S+ | \(Teil \d+\)$/g, " ").toLowerCase().match(/\d+(?:[.,]\d+)*|[\p{L}\p{N}_]+/gu) ?? [];
const anyNumber = (words: string[]) => words.map((w) => w.replace(/\d+(?:[.,]\d+)*/g, "#"));
const highest = (roles: Role[]) => roles.reduce<Role | null>((x, y) => (x && ROLE_RANK[x] >= ROLE_RANK[y] ? x : y), null);

/** Word sequences of the live sections → the lowest role that reads them today: whole sentences and items of a list, and of the documents
 *  `near` also headings, table cells and the same words with another number. Returns the roles of those that stand in a text; with another
 *  number only where the text itself is not live. Mirrors protected_text and taken_roles in engine/staging.py. */
function protectedText(live: LiveChunk[], near: Set<string | null>): (text: string) => Role[] {
  const known = new Map<string, Role>(), lengths = new Map<string, Set<number>>(); // lengths: by the first two words
  for (const c of live) {
    const nearBy = near.has(c.docName);
    // shortcut: no list of abbreviations as in Python, so a sentence counts whole and in its pieces: stricter, never looser
    const whole = [...splitSentences(c.content), ...c.content.split(/(?<=[.!?])\s+|\n+|\s+(?=Tabelle \[)/)];
    const parts = [...(nearBy ? [c.section] : []), ...whole.flatMap((x) => x.split(/[;\n•]|: /))];
    if (nearBy) whole.push(...whole.filter((x) => x.startsWith("Tabelle [")).flatMap((x) => x.split(" | ")));
    // two words are a sentence ("Boni entfallen."), but as a part only with a number ("Es gilt: …", "Allgemeine Hinweise")
    for (const words of [...whole.map(wordsOf).filter((w) => w.length > 1), ...parts.map(wordsOf).filter((w) => w.length > 2 || (w.length === 2 && w.some((x) => /^\d/.test(x))))])
      for (const w of nearBy ? [words, anyNumber(words)] : [words]) {
        const key = w.join(" "), start = `${w[0]} ${w[1]}`, role = known.get(key);
        if (!role || ROLE_RANK[c.minRole] < ROLE_RANK[role]) known.set(key, c.minRole);
        lengths.set(start, (lengths.get(start) ?? new Set()).add(w.length));
      }
  }
  return (text) => {
    const words = wordsOf(text), blurred = anyNumber(words), out: Role[] = [];
    for (let i = 0; i < words.length - 1; i++)
      for (const n of new Set([words, blurred].flatMap((w) => [...(lengths.get(`${w[i]} ${w[i + 1]}`) ?? [])]))) {
        const role = known.get(words.slice(i, i + n).join(" ")) ?? known.get(blurred.slice(i, i + n).join(" "));
        if (role) out.push(role);
      }
    return out;
  };
}

/** The role that protects a text in the document it comes from (`series`), wherever it stands there now. The same text: that of its section.
 *  A changed one: the highest of the section it replaces, the most similar one and everything it takes over word for word. Mirrors source_role. */
function sourceRole(series: LiveChunk[], taken: (text: string) => Role[]): (section: string, text: string, match?: LiveChunk) => Role | null {
  const old = series.map((c) => ({ role: c.minRole, text: c.content.trim(), words: contentTokens(c.content) }));
  return (section, text, match) => {
    const same = old.filter((c) => c.text === text.trim()).map((c) => c.role);
    let roles: Role[];
    if (match?.content.trim() === text.trim()) {
      roles = [match.minRole];
      if (wordsOf(match.section).join(" ") === wordsOf(section).join(" ")) return match.minRole;
    } else if (same.length) roles = [same.reduce((x, y) => (ROLE_RANK[y] < ROLE_RANK[x] ? y : x))];
    else {
      const words = contentTokens(text);
      const near = old.map((c) => ({ role: c.role, sim: overlapOf(words, c.words) })), top = near.reduce((x, c) => Math.max(x, c.sim), 0.5);
      roles = [...(match ? [match.minRole] : []), ...near.filter((c) => c.sim === top).map((c) => c.role), ...taken(text)];
    }
    return highest([...roles, ...taken(section)]);
  };
}

const downgrade = (docName: string, n: number, was: Role, now: Role): Conflict => ({
  id: uid("cf"), kind: "downgrade", chunkId: "", docName, section: "Leserolle", quote: `${was} → ${now}`, minRole: was, similarity: 1, severity: "high", status: "open", ticketId: null, verifiedBy: "rules",
  message: `Leserolle wird herabgestuft: ${n} Abschnitt(e) bisher ab ${was}, künftig ab ${now} lesbar. Freigabe nur per Override mit Begründung.`,
});
const stagedText = (d: StagedDiff) => JSON.stringify(d.submitted ? [d.submitted.minRole, d.submitted.partial, d.submitted.sections.map((x) => [x.section, x.content])]
  : [d.hunks.map((h) => [h.section, h.minRole, h.newContent]), d.removedChunkIds]);

const MAX_STAGE_CHUNKS = 1000; // per document; more is reported as a conflict, never cut silently (same in engine/staging.py)

interface Submission { docName: string; title: string; trusted: boolean; submitted: Submitted }

// The whole submission against the one document it replaces, with the eyes of `by`. Repeated when L3 decides which one that is.
function compare(db: Db, by: Role, { docName, title, trusted, submitted }: Submission, replacesDoc: string | null) {
  const { sections } = submitted;
  const visible = db.live_chunks.filter((c) => ROLE_RANK[c.minRole] <= ROLE_RANK[by]);
  const baseDocs = replacesDoc ? [replacesDoc] : [];
  const series = visible.filter((c) => c.docName === replacesDoc);

  // align each new chunk to at most one old chunk (the same text first: a new section moves all numbers; then the § number, then token overlap)
  const pairs: [number, number, number][] = [];
  const tokens = series.map((c) => contentTokens(c.content));
  sections.forEach((ch, i) => {
    const mine = contentTokens(ch.content);
    series.forEach((old, j) => {
      const num = /^§(\d+(?:\.\d+)*)/.exec(old.section)?.[1];
      const sameNumber = num !== undefined && num === /^§(\d+(?:\.\d+)*)/.exec(ch.section)?.[1];
      const sameText = old.content.trim() === ch.content.trim(), ov = overlapOf(mine, tokens[j]);
      if (sameText || sameNumber || ov >= 0.5) pairs.push([4 * Number(sameText) + 2 * Number(sameNumber) + ov, i, j]); // the parts of a long section share a number
    });
  });
  pairs.sort((x, y) => y[0] - x[0]);
  const match = new Map<number, number>();
  const usedOld = new Set<number>();
  for (const [, i, j] of pairs) if (!match.has(i) && !usedOld.has(j)) (match.set(i, j), usedOld.add(j));

  const hunks: DiffHunk[] = [];
  let unchanged = 0;
  let roleChanges = 0;
  const roleOf = sourceRole(series, protectedText(series, new Set(baseDocs)));
  const seriesRoles = series.map((c) => c.minRole).sort((x, y) => ROLE_RANK[x] - ROLE_RANK[y]);
  sections.forEach((ch, i) => {
    const old = match.has(i) ? series[match.get(i)!] : undefined;
    // role that protects this text today; a clause new to an existing document: the document's lowest
    const protectedBy = roleOf(ch.section, ch.content, old);
    const oldMinRole = protectedBy ?? seriesRoles[0] ?? null;
    // the inbox names no role: a new version keeps the role of what it replaces
    const minRole = trusted ? (protectedBy ?? seriesRoles.at(-1) ?? submitted.minRole) : submitted.minRole;
    const sameHeading = !!old && (ch.section.startsWith("§0 Vorbemerkung") || headingWords(old.section) === headingWords(ch.section));
    if (old && sameHeading && old.content.trim() === ch.content.trim()) {
      if (old.minRole === minRole) return void unchanged++;
      roleChanges++;
    }
    const section = ch.section.startsWith("§0 Vorbemerkung") ? (old?.section ?? `§1 ${title.slice(0, 40)}`) : ch.section;
    hunks.push({
      id: ch.id, section, minRole, oldMinRole, oldChunkId: old?.id ?? null, oldDocName: old?.docName ?? null,
      oldSection: old?.section ?? null, oldContent: old?.content ?? null, newContent: ch.content, ...(ch.instr ? { instr: ch.instr } : {}),
    });
  });
  const removedChunkIds = submitted.partial ? [] : series.filter((_, j) => !usedOld.has(j)).map((c) => c.id); // a dropped section alone is a change too

  const merged = new Map<string, Conflict>();
  for (const h of hunks)
    for (const c of detectConflicts(db, h.newContent, series.map((x) => x.id), new Set(baseDocs), ROLE_RANK[by]))
      if (!merged.has(c.chunkId) || merged.get(c.chunkId)!.similarity < c.similarity) merged.set(c.chunkId, { ...c, hunkId: h.id });
  const found = [...merged.values()].sort((x, y) => y.similarity - x.similarity);
  const lowered = hunks.filter((h) => h.oldMinRole && ROLE_RANK[h.minRole] < ROLE_RANK[h.oldMinRole]);
  if (lowered.length) { // more people could read it after the merge: only an override with a reason releases it
    const was = lowered.map((h) => h.oldMinRole!).reduce((x, y) => (ROLE_RANK[y] > ROLE_RANK[x] ? y : x));
    found.unshift(downgrade(docName, lowered.length, was, submitted.minRole));
  }
  return { hunks, removedChunkIds, unchanged, roleChanges, found, baseDocs, base: baseHash(db, baseDocs) };
}

const MAX_CONFLICTS = 6;
const shownOf = (found: Conflict[]) => { // approveDiff adds the others before anything is released
  const rules = found.filter((c) => !c.kind);
  return { conflicts: [...found.filter((c) => c.kind), ...rules.slice(0, MAX_CONFLICTS)], unshown: Math.max(0, rules.length - MAX_CONFLICTS) };
};

function summaryOf(hunks: DiffHunk[], removed: string[], unchanged: number, roleChanges: number, conflicts: Conflict[], unshown: number): string {
  const cut = conflicts.find((c) => c.kind === "truncated")?.quote;
  const aimed = hunks.filter((h) => h.instr?.length || INSTRUCTION.test(norm(`${h.section}\n${h.newContent}`))).length;
  const unjudged = hunks.filter((h) => !h.instr).length;
  return `${cut ? `ABGESCHNITTEN: ${cut} · ` : ""}${aimed ? `ACHTUNG: ${aimed} Abschnitt(e) enthalten Text, der sich an die KI richtet (in Antworten ausgeblendet) · ` : ""}` +
    `${unjudged ? `${unjudged} Abschnitt(e) ohne Prüfmodell nur per Textmuster auf KI-Anweisungen geprüft · ` : ""}` +
    `${hunks.length} geänderte/neue Abschnitt(e), ${unchanged} unverändert, ${roleChanges ? `${roleChanges} nur Rolle geändert, ` : ""}${removed.length ? `${removed.length} entfallen, ` : ""}${conflicts.length} Konflikt(e)` +
    `${unshown ? `, ${unshown} weitere nicht gezeigt (kommen bei der Freigabe dazu)` : ""} · Engine: ${LOCAL_ENGINE}`;
}

// Core of Pipeline A inside an open transaction (shared by manual staging and the watched-inbox connector).
export function stageInTx(db: Db, a: Actor, p: StageInput): R<{ diff: StagedDiff; stats: StageStats }> {
  const t0 = performance.now();
  if (!(p.minRole in ROLE_RANK)) return fail(400, "BAD_ROLE", "Ungültige Min-Role.");
  if (ROLE_RANK[p.minRole] > ROLE_RANK[a.role]) return fail(403, "FORBIDDEN", `Min-Role ${p.minRole} übersteigt Ihre Clearance (${a.role}).`);
  if (!DOC_NAME_RE.test(p.docName)) return fail(400, "BAD_TARGET", "Dokumentname: 3–120 Zeichen (Buchstaben, Ziffern, Leerzeichen, . _ - & , ( )).");
  if (p.text.length > 200_000) return fail(413, "TOO_LARGE", "Text zu groß.");

  const { title: docTitle, chunks } = chunkDocument(p.text);
  if (!chunks.length) return fail(422, "EMPTY_DOCUMENT", "Im Dokument wurde kein auswertbarer Text gefunden.");
  const picked = chunks.slice(0, MAX_STAGE_CHUNKS);

  const visible = db.live_chunks.filter((c) => ROLE_RANK[c.minRole] <= ROLE_RANK[a.role]);
  const draft = releaseStatus(p.docName, p.title || docTitle || "", p.text);
  const replacesDoc = p.replaces // a document marked as not released never replaces a released one
    ? (visible.find((c) => c.docName === p.replaces) ?? visible.find((c) => c.docName.toLowerCase() === p.replaces!.toLowerCase()))?.docName ?? null
    : draft ? null : (visible.find((c) => c.docName === p.docName) ?? visible.find((c) => c.docName.toLowerCase() === p.docName.toLowerCase()))?.docName ?? null; // the same name only, else L3 decides
  if (p.replaces && !replacesDoc) return fail(404, "REPLACES_NOT_FOUND", `Zieldokument „${p.replaces}“ ist nicht in der Live-DB.`);
  if (p.replaces && visible.some((c) => c.docName !== replacesDoc && c.docName.toLowerCase() === p.docName.toLowerCase()))
    return fail(409, "NAME_TAKEN", `„${p.docName}“ ist schon ein anderes gültiges Dokument. Bitte einen anderen Namen wählen oder dieses Dokument ersetzen.`);
  const submitted: Submitted = { minRole: p.minRole, partial: !!p.partial, sections: picked.map((ch) => ({ id: uid("h"), section: ch.section, content: ch.content })) };
  const title = (p.title || docTitle || p.docName).slice(0, 120);
  if (p.trustedAuthor && !replacesDoc) { // the inbox names no role: the highest one of the documents this may be a version of
    const near = similarIn(db.live_chunks)({ docName: p.docName, replacesDoc, submitted } as StagedDiff);
    submitted.minRole = db.live_chunks.filter((c) => near.includes(c.docName)).reduce<Role>((x, c) => (ROLE_RANK[c.minRole] > ROLE_RANK[x] ? c.minRole : x), p.minRole);
  }
  const { hunks, removedChunkIds, unchanged, roleChanges, found, baseDocs, base } = compare(db, a.role, { docName: p.docName, title, trusted: !!p.trustedAuthor, submitted }, replacesDoc);
  if (!hunks.length && !removedChunkIds.length) return fail(409, "NO_CHANGES", "Keine Änderungen gegenüber der Live-Version erkannt.");

  const { conflicts, unshown } = shownOf(found);
  if (chunks.length > MAX_STAGE_CHUNKS) // never cut silently: shown first, released only by an override with a reason
    conflicts.unshift({
      id: uid("cf"), kind: "truncated", chunkId: "", docName: p.docName, section: "Dokumentumfang", quote: `${MAX_STAGE_CHUNKS} von ${chunks.length} Abschnitten`, similarity: 1, severity: "high", status: "open", ticketId: null, verifiedBy: "rules",
      message: `Dokument zu lang: nur die ersten ${MAX_STAGE_CHUNKS} von ${chunks.length} Abschnitten sind im Diff; der Rest fehlt (und fehlt nach der Freigabe auch in der Live-Version). Bitte das Dokument teilen; Freigabe nur per Override mit Begründung.`,
    });
  if (draft)
    conflicts.unshift({
      id: uid("cf"), kind: "draft", chunkId: "", docName: p.docName, section: "Dokumentstatus", quote: draft, similarity: 1, severity: "high", status: "open", ticketId: null, verifiedBy: "rules",
      message: `Dokument ist als nicht freigegeben gekennzeichnet (${draft}). Freigabe nur per Override mit Begründung.`,
    });

  const diff: StagedDiff = {
    id: uid("diff"), title, docName: p.docName, replacesDoc,
    author: authorLabel(a, p), submitterRole: a.role,
    uploadedAt: [nowIso(), ...db.live_chunks.map((c) => c.updatedAt)].reduce((x, y) => (y > x ? y : x)), // never older than the live text, also after the clock was set back
    summary: summaryOf(hunks, removedChunkIds, unchanged, roleChanges, conflicts, unshown),
    sha256: sha256(hunks.length ? hunks.map((h) => h.newContent).join("\n") : p.text), targetCollection: COLLECTION, status: "pending",
    decidedAt: null, decidedBy: null, decisionNote: null, hunks, removedChunkIds, baseDocs, base, conflicts, submitted, ...(replacesDoc ? { replacement: "replaces" as const } : {}),
  };
  const duplicate = db.staged_diffs.find((d) => d.status === "pending" && d.docName === p.docName && d.author === diff.author && !d.ownBeside && !isStale(db, d)
    && d.base === diff.base && stagedText(d) === stagedText(diff));
  if (duplicate) // idempotent re-submit (e.g. after a gateway timeout), only of one's own
    return { ok: true as const, diff: duplicate, stats: { chunks: picked.length, changed: duplicate.hunks.length, unchanged, conflicts: duplicate.conflicts.length, engineMode: LOCAL_ENGINE, latencyMs: { total: Math.round(performance.now() - t0) } } };
  db.staged_diffs.push(diff);
  appendAudit(db, { actor: a.email, role: a.role, action: "POLICY_STAGED", target: p.docName, status: "SUCCESS", detail: `${hunks.length} Abschnitt(e), ${removedChunkIds.length ? `${removedChunkIds.length} entfallen, ` : ""}${conflicts.length} Konflikt(e)${unshown ? `, ${unshown} weitere nicht gezeigt` : ""}, SHA-256 ${diff.sha256.slice(0, 12)}…, Engine ${LOCAL_ENGINE}` });
  return {
    ok: true as const, diff,
    stats: { chunks: picked.length, changed: hunks.length, unchanged, conflicts: conflicts.length, engineMode: LOCAL_ENGINE, latencyMs: { total: Math.round(performance.now() - t0) }, ...(chunks.length > MAX_STAGE_CHUNKS ? { truncatedFrom: chunks.length } : {}) },
  };
}

export function stageDocument(token: string | null, p: StageInput): Promise<R<{ diff: StagedDiff; stats: StageStats }>> {
  return transact((db) => {
    const a = authorize(db, token, "L2", "stage_file", String(p.docName));
    if (isFail(a)) return a;
    const out = stageInTx(db, a, p);
    if (isFail(out)) return out;
    // the author gets back what they may read: a draft already submitted may carry what L3 has seen since
    const { submitted: _s, similarDocs: _d, replacement: _r, base: _b, baseDocs: _bd, submitterRole: _sr, ...diff } = out.diff;
    return { ...out, diff: { ...diff, conflicts: diff.conflicts.filter((c) => ROLE_RANK[c.minRole ?? (c.kind ? "L1" : "L3")] <= ROLE_RANK[a.role]) } };
  });
}

// Pasted-text variant: an existing target document ⇒ next version replaces it, otherwise a new document.
export async function stagePolicy(token: string | null, p: { title: string; targetDoc: string; newText: string; minRole: string }): Promise<R<{ diff: StagedDiff; stats: StageStats }>> {
  const target = String(p.targetDoc ?? "").trim();
  const title = String(p.title ?? "").trim();
  const text = String(p.newText ?? "").trim();
  if (title.length < 3 || title.length > 120) return fail(400, "BAD_TITLE", "Titel: 3–120 Zeichen.");
  if (!DOC_NAME_RE.test(target)) return fail(400, "BAD_TARGET", "Zieldokument: 3–120 Zeichen (Buchstaben, Ziffern, Leerzeichen, . _ - & , ( )).");
  if (text.length < 10 || text.length > 2000) return fail(400, "BAD_TEXT", "Regeltext: 10–2000 Zeichen.");
  const { existing, next } = await transact((db) => {
    const role = actorFor(db, token).role; // a hidden document of that name is reported at approval only
    const names = db.live_chunks.filter((c) => ROLE_RANK[c.minRole] <= ROLE_RANK[role]).map((c) => c.docName);
    const existing = names.find((n) => n.toLowerCase() === target.toLowerCase()) ?? null;
    let next = target;
    if (existing) for (next = bumpVersion(existing); names.some((n) => n.toLowerCase() === next.toLowerCase()); ) next = bumpVersion(next);
    return { existing, next };
  });
  return stageDocument(token, {
    docName: existing ? next : /\.[A-Za-z0-9]{1,5}$/.test(target) ? target : `${target}.md`,
    title, text, minRole: p.minRole as Role, replaces: existing, partial: true,
  });
}

/** The text in force is no longer the one this diff was compared with: it can only be submitted again. */
export function isStale(db: Db, diff: StagedDiff): boolean {
  return [
    ...diff.hunks.filter((h) => h.oldChunkId).map((h) => ({ id: h.oldChunkId!, content: h.oldContent })),
    ...(diff.removedChunkIds ?? []).map((id) => ({ id, content: null })),
  ].some(({ id, content }) => {
    const current = db.live_chunks.find((c) => c.id === id);
    return !current || (content !== null && current.content !== content);
  }) || ( // replaced or withdrawn since: the draft does not list the unchanged sections, alone it is a fragment
    !!diff.replacesDoc && !db.live_chunks.some((c) => c.docName === diff.replacesDoc)
  ) || ( // the author and the CISO saw a diff against this very text; a second diff of the same document would mix with the first
    !diff.submitted && !!diff.replacesDoc && diff.replacesDoc.toLowerCase() !== diff.docName.toLowerCase() // of an older version, which chose the document by its name
  ) || (
    diff.base !== undefined && diff.base !== baseHash(db, diff.baseDocs ?? [])
  );
}

export function approveDiff(token: string | null, diffId: string, override: boolean, overrideReason = "", minRole = ""): Promise<R<{ merged: number; superseded: number; docName: string }>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "approve", diffId);
    if (isFail(a)) return a;
    if (minRole && !Object.hasOwn(ROLE_RANK, minRole)) return fail(400, "BAD_ROLE", "Ungültige Min-Role.");
    const idx = db.staged_diffs.findIndex((d) => d.id === diffId && d.status === "pending");
    if (idx < 0) return fail(404, "NOT_FOUND", "Pending-Diff nicht gefunden.");
    const diff = db.staged_diffs[idx];
    if (isStale(db, diff)) {
      appendAudit(db, { actor: a.email, role: a.role, action: "MERGE_BLOCKED", target: diff.docName, status: "DENIED", detail: "Staging-Basis ist nicht mehr aktuell" });
      return fail(409, "STALE_DIFF", "Die Live-Version hat sich seit dem Staging geändert. Bitte erneut diffen.");
    }
    if (nameTaken(db, diff)) { // e.g. above the author's role, or a draft version
      appendAudit(db, { actor: a.email, role: a.role, action: "MERGE_BLOCKED", target: diff.docName, status: "DENIED", detail: "Vor der Freigabe fehlt eine Entscheidung" }); // L2 reads the log: it does not name the other document
      return fail(409, "NAME_TAKEN", `„${diff.docName}“ ist schon ein anderes gültiges Dokument. Bitte unter einem anderen Namen oder als dessen neue Version einreichen.`);
    }
    const waiting = undecided(db, diff);
    if (waiting.length) { // also with an override: whether another document ends is a decision of its own
      diff.similarDocs = similarIn(db.live_chunks)(diff);
      appendAudit(db, { actor: a.email, role: a.role, action: "MERGE_BLOCKED", target: diff.docName, status: "DENIED", detail: "Vor der Freigabe fehlt eine Entscheidung" }); // L2 reads the log and may not know the similar documents
      return fail(409, "REPLACEMENT_UNDECIDED", `Ähnliche Dokumente in Kraft: ${waiting.slice(0, 5).join(", ")}${waiting.length > 5 ? ` und ${waiting.length - 5} weitere` : ""}. Bitte zuerst entscheiden: ersetzt dieses Dokument eines davon, oder ist es ein eigenes?`);
    }
    // documents imported together saw no live text to compare with: check against what went live since (mirrors approval_conflicts in engine/staging.py)
    const known = new Set([...diff.conflicts.map((c) => c.chunkId), ...(diff.removedChunkIds ?? [])]);
    const own = new Set([diff.replacesDoc, ...diff.hunks.map((h) => h.oldDocName)].filter((x): x is string => !!x));
    // sections of this document above the submitter's role stay live unseen: a rule in the draft may contradict them
    const above = (c: LiveChunk) => ROLE_RANK[c.minRole] > ROLE_RANK[diff.submitterRole ?? "L3"];
    const unseen = db.live_chunks.filter((c) => own.has(c.docName) && !known.has(c.id) && above(c));
    const skip = [...known, ...db.live_chunks.filter((c) => own.has(c.docName) && !above(c)).map((c) => c.id)];
    const found = new Map<string, Conflict>();
    for (const h of diff.hunks) // against every role: only L3 approves, and the snapshot hides conflicts with clauses above the reader's role
      for (const c of detectConflicts(db, h.newContent, skip, new Set(), ROLE_RANK.L3))
        if (!found.has(c.chunkId) || found.get(c.chunkId)!.similarity < c.similarity) found.set(c.chunkId, { ...c, hunkId: h.id });
    // text that only a stricter role reads today, in this document or another: neither the comparison nor the submitter need have seen it
    const roleOf = sourceRole(db.live_chunks.filter((c) => own.has(c.docName)), protectedText(db.live_chunks, new Set([...own, ...similarIn(db.live_chunks)(diff)])));
    const rose = diff.hunks.map((h) => ({ now: (minRole || h.minRole) as Role, was: roleOf(h.section, h.newContent, db.live_chunks.find((c) => c.id === h.oldChunkId)) })).filter((x): x is { now: Role; was: Role } => !!x.was && ROLE_RANK[x.was] > ROLE_RANK[x.now]);
    const was = highest(rose.map((x) => x.was)), told = highest(diff.conflicts.filter((c) => c.kind === "downgrade").map((c) => c.minRole ?? "L1"));
    if (was && ROLE_RANK[was] > ROLE_RANK[told ?? "L1"])
      found.set("role", downgrade(diff.docName, rose.length, was, rose.map((x) => x.now).reduce((x, y) => (ROLE_RANK[y] < ROLE_RANK[x] ? y : x))));
    if (found.size) { // stops even an override: nobody has seen these yet; the next attempt knows them
      const added = [...found.values()].sort((x, y) => y.similarity - x.similarity);
      diff.conflicts.push(...added);
      appendAudit(db, { actor: a.email, role: a.role, action: "MERGE_BLOCKED", target: diff.docName, status: "DENIED", detail: `${added.length} neue(r) Konflikt(e) seit dem Staging: ${added.map((c) => c.id).join(", ")}` });
      return fail(409, "CONFLICTS_ADDED", `${added.length} neue(r) Konflikt(e) mit inzwischen freigegebenen Dokumenten. Bitte prüfen und erneut freigeben.`);
    }
    const open = diff.conflicts.filter((c) => {
      if (c.status === "open" || c.kind) return true; // draft, truncated or downgrade: only an override releases it
      const ticket = c.ticketId ? db.tickets.find((t) => t.id === c.ticketId) : null;
      return !ticket || ticket.status !== "resolved";
    });
    if (open.length && override !== true) {
      appendAudit(db, { actor: a.email, role: a.role, action: "MERGE_BLOCKED", target: diff.docName, status: "DENIED", detail: `${open.length} ungelöste(r) Konflikt(e): ${open.map((c) => c.id).join(", ")}` });
      return fail(409, "CONFLICT_UNRESOLVED", "Ungelöste Konflikte: Sync-Ticket erstellen und erledigen oder Override mit Begründung bestätigen.");
    }
    const overrideNote = String(overrideReason ?? "").trim().slice(0, 500);
    if (open.length && overrideNote.length < 10) return fail(400, "OVERRIDE_REASON_REQUIRED", "Für einen Override ist eine Begründung (mind. 10 Zeichen) erforderlich.");

    // the reading role of a NEW document may be set here (the inbox stages all of them as L2); mirrors approve_diff in engine/staging.py
    let roleNote = "";
    const stagedRole = diff.hunks.map((h) => h.minRole).reduce<Role>((x, y) => (ROLE_RANK[y] > ROLE_RANK[x] ? y : x), diff.hunks.length || !minRole ? "L1" : (minRole as Role)); // no hunks: only sections removed
    if (minRole && minRole !== stagedRole) {
      if (diff.replacesDoc || diff.hunks.some((h) => h.oldChunkId || h.oldMinRole))
        return fail(400, "ROLE_FIXED", "Die Leserolle eines bestehenden Dokuments ändert man, indem man es mit der neuen Rolle erneut einreicht.");
      // the connector's L2 is a default nobody chose; below a role a person chose, the CISO says why
      if (ROLE_RANK[minRole as Role] < ROLE_RANK[stagedRole] && !(diff.author === CONNECTOR_AUTHOR && stagedRole === "L2") && overrideNote.length < 10)
        return fail(400, "ROLE_REASON_REQUIRED", `Eingereicht als ${stagedRole}: Für eine niedrigere Leserolle ist eine Begründung (mind. 10 Zeichen) erforderlich.`);
      roleNote = `; Leserolle ${stagedRole} → ${minRole}${overrideNote ? ` (Begründung: ${overrideNote})` : ""}`;
    }

    // a withdrawn document (or one named like it) comes back under the role it had: below it, the CISO says why
    const lowest = roleNote ? (minRole as Role) : diff.hunks.map((h) => h.minRole).reduce<Role>((x, y) => (ROLE_RANK[y] < ROLE_RANK[x] ? y : x), "L3");
    if (!db.live_chunks.some((c) => diff.removedChunkIds?.includes(c.id) || diff.hunks.some((h) => h.oldChunkId === c.id))) {
      const floor = withdrawn(db).filter((w) => sameSeries(w.docName, diff.docName)).reduce<Role>((r, w) => (ROLE_RANK[w.role] > ROLE_RANK[r] ? w.role : r), "L1");
      if (ROLE_RANK[lowest] < ROLE_RANK[floor]) {
        if (overrideNote.length < 10)
          return fail(400, "ROLE_REASON_REQUIRED", `Ein zurückgezogenes Dokument dieses Namens war bis ${floor} geschützt: Leserolle ${floor} wählen oder die niedrigere begründen (mind. 10 Zeichen).`);
        roleNote += `; Leserolle ${lowest} trotz zurückgezogener Fassung bis ${floor} (Begründung: ${overrideNote})`;
      }
    }

    // the same for a document of its own beside similar ones that fewer people may read
    const similar = diff.replacesDoc ? [] : similarIn(db.live_chunks)(diff);
    const beside = db.live_chunks.filter((c) => similar.includes(c.docName)).reduce<Role>((r, c) => (ROLE_RANK[c.minRole] > ROLE_RANK[r] ? c.minRole : r), "L1");
    if (ROLE_RANK[lowest] < ROLE_RANK[beside]) {
      if (overrideNote.length < 10)
        return fail(400, "ROLE_REASON_REQUIRED", `Ein ähnliches Dokument ist bis ${beside} geschützt: Leserolle ${beside} wählen oder die niedrigere begründen (mind. 10 Zeichen).`);
      roleNote += `; Leserolle ${lowest} (Begründung: ${overrideNote})`;
    }

    if (minRole && minRole !== stagedRole) for (const h of diff.hunks) h.minRole = minRole as Role; // only now: a refused approval must not change the diff

    const unchangedLive = recordedLiveHash(db) === liveHash(db); // else the mismatch stays visible: nothing new is recorded
    let superseded = 0;
    const ts = nowIso();
    const removed = new Set(diff.removedChunkIds ?? []);
    const ending = new Set([...removed, ...diff.hunks.map((h) => h.oldChunkId)]);
    const oldVersion = archive(db, [...db.live_chunks.filter((c) => ending.has(c.id)).map((c) => c.docName), ...(diff.replacesDoc ? [diff.replacesDoc] : [])], a.email, diff.docName);
    for (const h of diff.hunks) {
      if (h.oldChunkId) {
        const before = db.live_chunks.length;
        db.live_chunks = db.live_chunks.filter((c) => c.id !== h.oldChunkId);
        superseded += before - db.live_chunks.length;
      }
      db.live_chunks.push({ id: uid("chk"), docName: diff.docName, section: h.section, minRole: h.minRole, content: h.newContent, updatedAt: ts, sha256: sha256(`${diff.docName}|${h.section}|${h.newContent}`), approvedBy: a.email, ...(h.instr ? { instr: h.instr } : {}) });
    }
    if (removed.size) {
      const before = db.live_chunks.length;
      db.live_chunks = db.live_chunks.filter((c) => !removed.has(c.id));
      superseded += before - db.live_chunks.length;
    }
    if (diff.replacesDoc) {
      for (const c of db.live_chunks) {
        if (c.docName === diff.replacesDoc) {
          c.docName = diff.docName;
          c.sha256 = sha256(`${c.docName}|${c.section}|${c.content}`);
        }
      }
    }
    db.staged_diffs.splice(idx, 1);
    db.meta.liveVersion += 1;
    const resolution = open.length ? `Override (${open.length} Konflikt akzeptiert: ${open.map((c) => c.id).join(", ")}; Begründung: ${overrideNote})` : diff.conflicts.length ? `Konflikte per Sync-Ticket adressiert (${diff.conflicts.map((c) => c.ticketId).join(", ")})` : "keine Konflikte";
    appendAudit(db, { actor: a.email, role: a.role, action: "APPROVED_AND_MERGED", target: diff.docName, status: "SUCCESS", detail: `${diff.ownBeside ? `${diff.id} freigegeben` : `${diff.hunks.length} Abschnitt(e) live, ${superseded} ersetzt`}; ${resolution}${roleNote}${oldVersion}${unchangedLive ? `; Bestand ${liveHash(db)}` : ""}` });
    return { ok: true as const, merged: diff.hunks.length, superseded, docName: diff.docName };
  });
}

/** L3 says whether a draft replaces a document in force (`target`) or stands beside those it was shown (`beside`). It is compared
 *  again and keeps its id; the approval is a separate step, and until then the decision can be changed. */
export function decideReplacement(token: string | null, diffId: string, target: string | null, beside: string[]): Promise<R<{ diff: StagedDiff }>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "decide_replacement", diffId);
    if (isFail(a)) return a;
    const diff = db.staged_diffs.find((d) => d.id === diffId && d.status === "pending");
    if (!diff) return fail(404, "NOT_FOUND", "Pending-Diff nicht gefunden.");
    const live = new Set(db.live_chunks.map((c) => c.docName));
    const replaces = !target ? null : live.has(target) ? target : [...live].find((n) => n.toLowerCase() === target.toLowerCase()) ?? null;
    if (target && !replaces) return fail(404, "REPLACES_NOT_FOUND", `„${target}“ ist nicht in Kraft.`);
    if ([...live].some((n) => n.toLowerCase() === diff.docName.toLowerCase() && n !== replaces))
      return fail(409, "NAME_TAKEN", `„${diff.docName}“ ist schon ein anderes gültiges Dokument. Bitte dieses ersetzen oder die Datei umbenennen.`);
    if (!diff.submitted) { // an older draft: the hunks are the whole text only if nothing was compared
      if (diff.replacesDoc || diff.hunks.some((h) => h.oldChunkId)) return fail(409, "STALE_DIFF", "Dieser Entwurf stammt aus einer älteren Version. Bitte das Dokument erneut einreichen.");
      diff.submitted = { minRole: diff.hunks.map((h) => h.minRole).reduce((x, y) => (ROLE_RANK[y] > ROLE_RANK[x] ? y : x)), partial: false, sections: diff.hunks.map((h) => ({ id: h.id, section: h.section, content: h.newContent, ...(h.instr ? { instr: h.instr } : {}) })) };
    }
    const next = compare(db, a.role, { docName: diff.docName, title: diff.title, trusted: diff.author === CONNECTOR_AUTHOR, submitted: diff.submitted }, replaces);
    // what was found before stays: the Python engine finds more than the rules here; a ticket belongs to one section
    const docOf = new Map(db.live_chunks.map((c) => [c.id, c.docName])), before = diff.conflicts.filter((c) => !c.kind);
    const again = next.found.map((c) => {
      const old = before.find((x) => x.chunkId === c.chunkId && x.hunkId === c.hunkId);
      return old && !c.kind ? { ...c, id: old.id, status: old.status, ticketId: old.ticketId, ticketResolved: old.ticketResolved } : c;
    });
    const kept = before.filter((c) => docOf.has(c.chunkId) && docOf.get(c.chunkId) !== replaces && next.hunks.some((h) => h.id === c.hunkId) && !again.some((x) => x.chunkId === c.chunkId));
    const { conflicts, unshown } = shownOf([...diff.conflicts.filter((c) => c.kind === "draft" || c.kind === "truncated"), ...kept, ...again]);
    Object.assign(diff, {
      replacesDoc: replaces, baseDocs: next.baseDocs, base: next.base, hunks: next.hunks, removedChunkIds: next.removedChunkIds, conflicts,
      summary: summaryOf(next.hunks, next.removedChunkIds, next.unchanged, next.roleChanges, conflicts, unshown),
      replacement: replaces ? "replaces" : "own", ownBeside: beside.filter((n) => live.has(n) && n !== replaces),
      ...(replaces ? { submitterRole: a.role } : {}), // compared with the eyes of L3: every section that ends is shown
    });
    diff.similarDocs = similarIn(db.live_chunks)(diff);
    appendAudit(db, { actor: a.email, role: a.role, action: "REPLACEMENT_DECIDED", target: diff.docName, status: "SUCCESS", detail: `${diff.id}: entschieden, ob ein anderes Dokument ersetzt wird` }); // not which: L2 reads the log
    return { ok: true as const, diff: { ...diff, submitted: undefined } };
  });
}

export function rejectDiff(token: string | null, diffId: string, reason: string): Promise<R<object>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "reject", diffId);
    if (isFail(a)) return a;
    const diff = db.staged_diffs.find((d) => d.id === diffId && d.status === "pending");
    if (!diff) return fail(404, "NOT_FOUND", "Pending-Diff nicht gefunden.");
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
