// SERVER ONLY. Pipeline A (local, md/txt): document series, conflicts, staging, approval/merge and rejection.
import { ROLE_RANK, type StageStats, type Conflict, type DiffHunk, type LiveChunk, type Role, type StagedDiff } from "../mock-store";
import { appendAudit, liveHash, recordedLiveHash } from "./audit";
import { authorize } from "./auth";
import { chunkDocument } from "./chunk";
import { archive, withdrawn } from "./history";
import { INSTRUCTION, LOCAL_ENGINE, STOP, norm, tokenize } from "./search";
import { transact } from "./store";
import { Actor, COLLECTION, CONNECTOR_AUTHOR, Db, R, fail, isFail, nowIso, sha256, uid } from "./types";

/* ───────────────────────── Pipeline A: staging, merge, reject ───────────────────────── */

const docFamily = (name: string) => name.replace(/_v\d+(\.[A-Za-z0-9]+)$/, "$1").replace(/_\d{4}(\.[A-Za-z0-9]+)$/, "$1").toLowerCase();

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
function detectConflicts(db: Db, text: string, ignoreChunkIds: string[], ignoreDocs: Set<string>, ignoreFamily: string, maxRank: number): Conflict[] {
  const mine = contentTokens(text);
  const out: Conflict[] = [];
  if (!numbersOf(text).size) return out;
  for (const c of db.live_chunks) {
    if (ROLE_RANK[c.minRole] > maxRank || ignoreChunkIds.includes(c.id) || ignoreDocs.has(c.docName) || docFamily(c.docName) === ignoreFamily) continue;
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

export function sameWords(a: string, b: string): boolean {
  const [x, y] = [nameWords(a), nameWords(b)];
  return x.size === y.size && [...x].every((t) => y.has(t));
}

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
  if (a.toLowerCase() === b.toLowerCase()) return true;
  const sa = seriesTokens(a);
  const sb = seriesTokens(b);
  if (!sa.size || !sb.size) return false;
  const common = [...sa].filter((t) => sb.has(t)).length;
  if (common < Math.min(sa.size, sb.size)) return false; // each name has a word of its own: two documents (same as same_series in Python)
  return common / Math.max(sa.size, sb.size) >= 0.5;
}

const overlapOf = (a: Set<string>, b: Set<string>) => [...a].filter((t) => b.has(t)).length / Math.max(1, Math.min(a.size, b.size));

// The one document in force that a submission is a new version of: the same name, the same name but for the version, or a
// similar name and at least half of its sections. A similar name alone is another document ("Hausordnung_Lager").
function baseOf(chunks: LiveChunk[], docName: string, texts: string[]): string | null {
  const names = [...new Set(chunks.map((c) => c.docName))];
  const same = names.find((n) => n === docName) ?? names.find((n) => n.toLowerCase() === docName.toLowerCase());
  if (same) return same;
  const newest = (n: string) => chunks.filter((c) => c.docName === n).map((c) => c.updatedAt).sort().at(-1)!;
  const versions = names.filter((n) => docFamily(n) === docFamily(docName)).sort((x, y) => newest(y).localeCompare(newest(x)));
  if (versions.length) return versions[0];
  const mine = texts.map(contentTokens);
  const kept = (n: string) => {
    const old = chunks.filter((c) => c.docName === n).map((c) => contentTokens(c.content));
    return old.filter((o) => mine.some((m) => overlapOf(m, o) >= 0.5)).length / old.length;
  };
  return names.filter((n) => sameSeries(n, docName)).map((n) => [kept(n), n] as const).filter(([k]) => k >= 0.5).sort((x, y) => y[0] - x[0])[0]?.[1] ?? null;
}

// Every section counts, also one above the author's role; the ids are random, so the hash gives nothing away.
export const baseHash = (db: Db, docs: string[]) =>
  sha256(JSON.stringify(db.live_chunks.filter((c) => docs.includes(c.docName)).map((c) => [c.id, c.docName, c.section, c.minRole, c.content]).sort((x, y) => (x[0] < y[0] ? -1 : 1))));

/* ── Pipeline A core: chunk → align to series → diff → conflicts ── */

// Unicode-aware (umlauts!) like Python's \w; names are NFC-normalised first because macOS hands out NFD file names.
// Same character rule as safe_doc_name in engine/ingest/parse.py: letters, digits, space . _ - & , ( ) — everything else → "_".
const DOC_NAME_RE = /^[\p{L}\p{N}_.\-&,() ]{3,120}$/u;
export const safeDocName = (name: string) => name.normalize("NFC").replace(/[^\p{L}\p{N}_.\-&,() ]/gu, "_").slice(0, 120);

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
const stagedText = (hunks: DiffHunk[], removed: string[] = []) => JSON.stringify([hunks.map((h) => [h.section, h.minRole, h.newContent]), removed]);

const MAX_STAGE_CHUNKS = 1000; // per document; more is reported as a conflict, never cut silently (same in engine/staging.py)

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
    : draft ? null : baseOf(visible, p.docName, picked.map((ch) => ch.content));
  if (p.replaces && !replacesDoc) return fail(404, "REPLACES_NOT_FOUND", `Zieldokument „${p.replaces}“ ist nicht in der Live-DB.`);
  if (replacesDoc && visible.some((c) => c.docName !== replacesDoc && c.docName.toLowerCase() === p.docName.toLowerCase()))
    return fail(409, "NAME_TAKEN", `„${p.docName}“ ist schon ein anderes gültiges Dokument. Bitte einen anderen Namen wählen oder dieses Dokument ersetzen.`);
  const baseDocs = replacesDoc ? [replacesDoc] : [];
  const series = visible.filter((c) => c.docName === replacesDoc);
  const near = visible.filter((c) => c.docName !== replacesDoc && sameSeries(c.docName, p.docName)); // similar name, stays in force

  // align each new chunk to at most one old chunk (same § number first, then token overlap)
  const pairs: [number, number, number][] = [];
  picked.forEach((ch, i) =>
    series.forEach((old, j) => {
      const num = /^§(\d+(?:\.\d+)*)/.exec(old.section)?.[1];
      if (num !== undefined && num === ch.number) return pairs.push([2, i, j]);
      const ov = overlapOf(contentTokens(ch.content), contentTokens(old.content));
      if (ov >= 0.5) pairs.push([ov, i, j]);
    })
  );
  pairs.sort((x, y) => y[0] - x[0]);
  const match = new Map<number, number>();
  const usedOld = new Set<number>();
  for (const [, i, j] of pairs) if (!match.has(i) && !usedOld.has(j)) (match.set(i, j), usedOld.add(j));

  const hunks: DiffHunk[] = [];
  let unchanged = 0;
  let roleChanges = 0;
  const seriesRoles = series.map((c) => c.minRole).sort((x, y) => ROLE_RANK[x] - ROLE_RANK[y]);
  picked.forEach((ch, i) => {
    const old = match.has(i) ? series[match.get(i)!] : undefined;
    // role that protects this text today: the replaced chunk's; a clause new to an existing document: the document's lowest
    const copied = near.filter((c) => ROLE_RANK[c.minRole] > ROLE_RANK[p.minRole] && overlapOf(contentTokens(ch.content), contentTokens(c.content)) >= 0.5).map((c) => c.minRole).sort().at(-1);
    const oldMinRole = old?.minRole ?? seriesRoles[0] ?? copied ?? null; // copied: text of a similarly named document, still protected there
    // the inbox names no role: a new version keeps the role of what it replaces
    const minRole = p.trustedAuthor ? (old?.minRole ?? seriesRoles.at(-1) ?? p.minRole) : p.minRole;
    const sameHeading = !!old && (ch.section.startsWith("§0 Vorbemerkung") || headingWords(old.section) === headingWords(ch.section));
    if (old && sameHeading && old.content.trim() === ch.content.trim()) {
      if (old.minRole === minRole) return void unchanged++;
      roleChanges++;
    }
    const section = ch.section.startsWith("§0 Vorbemerkung") ? (old?.section ?? `§1 ${(p.title || docTitle || p.docName).slice(0, 40)}`) : ch.section;
    hunks.push({
      id: uid("h"), section, minRole, oldMinRole, oldChunkId: old?.id ?? null, oldDocName: old?.docName ?? null,
      oldSection: old?.section ?? null, oldContent: old?.content ?? null, newContent: ch.content,
    });
  });
  const removedChunkIds = p.partial ? [] : series.filter((_, j) => !usedOld.has(j)).map((c) => c.id); // a dropped section alone is a change too
  if (!hunks.length && !removedChunkIds.length) return fail(409, "NO_CHANGES", "Keine Änderungen gegenüber der Live-Version erkannt.");

  const merged = new Map<string, Conflict>();
  for (const h of hunks)
    for (const c of detectConflicts(db, h.newContent, series.map((x) => x.id), new Set(baseDocs), docFamily(p.docName), ROLE_RANK[a.role]))
      if (!merged.has(c.chunkId) || merged.get(c.chunkId)!.similarity < c.similarity) merged.set(c.chunkId, { ...c, hunkId: h.id });
  const conflicts = [...merged.values()].sort((x, y) => y.similarity - x.similarity).slice(0, 6);
  const unshown = merged.size - conflicts.length; // approveDiff adds them before anything is released
  if (chunks.length > MAX_STAGE_CHUNKS) // never cut silently: shown first, released only by an override with a reason
    conflicts.unshift({
      id: uid("cf"), kind: "truncated", chunkId: "", docName: p.docName, section: "Dokumentumfang", quote: `${MAX_STAGE_CHUNKS} von ${chunks.length} Abschnitten`, similarity: 1, severity: "high", status: "open", ticketId: null, verifiedBy: "rules",
      message: `Dokument zu lang: nur die ersten ${MAX_STAGE_CHUNKS} von ${chunks.length} Abschnitten sind im Diff; der Rest fehlt (und fehlt nach der Freigabe auch in der Live-Version). Bitte das Dokument teilen; Freigabe nur per Override mit Begründung.`,
    });
  const lowered = hunks.filter((h) => h.oldMinRole && ROLE_RANK[h.minRole] < ROLE_RANK[h.oldMinRole]);
  if (lowered.length) { // more people could read it after the merge: only an override with a reason releases it
    const was = lowered.map((h) => h.oldMinRole!).reduce((x, y) => (ROLE_RANK[y] > ROLE_RANK[x] ? y : x));
    conflicts.unshift({
      id: uid("cf"), kind: "downgrade", chunkId: "", docName: p.docName, section: "Leserolle", quote: `${was} → ${p.minRole}`, similarity: 1, severity: "high", status: "open", ticketId: null, verifiedBy: "rules",
      message: `Leserolle wird herabgestuft: ${lowered.length} Abschnitt(e) bisher bis ${was}, künftig ab ${p.minRole} lesbar. Freigabe nur per Override mit Begründung.`,
    });
  }
  if (draft)
    conflicts.unshift({
      id: uid("cf"), kind: "draft", chunkId: "", docName: p.docName, section: "Dokumentstatus", quote: draft, similarity: 1, severity: "high", status: "open", ticketId: null, verifiedBy: "rules",
      message: `Dokument ist als nicht freigegeben gekennzeichnet (${draft}). Es ersetzt keine freigegebene Fassung; Freigabe nur per Override mit Begründung.`,
    });

  const stay = p.partial ? [] : [...new Set(near.filter((c) => c.minRole !== "L3").map((c) => c.docName))]; // L2 reads the summary
  const aimed = hunks.filter((h) => INSTRUCTION.test(norm(`${h.section}\n${h.newContent}`))).length;
  const aiNote = (aimed ? `ACHTUNG: ${aimed} Abschnitt(e) enthalten Text, der sich an die KI richtet (in Antworten ausgeblendet) · ` : "") +
    `${hunks.length} Abschnitt(e) ohne Prüfmodell nur per Textmuster auf KI-Anweisungen geprüft · `;
  const diff: StagedDiff = {
    id: uid("diff"), title: (p.title || docTitle || p.docName).slice(0, 120), docName: p.docName, replacesDoc,
    author: authorLabel(a, p), uploadedAt: nowIso(),
    summary: `${chunks.length > MAX_STAGE_CHUNKS ? `ABGESCHNITTEN: ${MAX_STAGE_CHUNKS} von ${chunks.length} Abschnitten · ` : ""}${aiNote}${hunks.length} geänderte/neue Abschnitt(e), ${unchanged} unverändert, ${roleChanges ? `${roleChanges} nur Rolle geändert, ` : ""}${removedChunkIds.length ? `${removedChunkIds.length} entfallen, ` : ""}${conflicts.length} Konflikt(e)${unshown ? `, ${unshown} weitere nicht gezeigt (kommen bei der Freigabe dazu)` : ""}${stay.length ? ` · ähnlich benannt, bleibt in Kraft: ${stay.join(", ")}` : ""} · Engine: ${LOCAL_ENGINE}`,
    sha256: sha256(hunks.length ? hunks.map((h) => h.newContent).join("\n") : p.text), targetCollection: COLLECTION, status: "pending",
    decidedAt: null, decidedBy: null,     decisionNote: null, hunks, removedChunkIds, baseDocs, base: baseHash(db, baseDocs), conflicts,
  };
  const duplicate = db.staged_diffs.find((d) => d.status === "pending" && d.docName === p.docName && !isStale(db, d) && d.base === diff.base && stagedText(d.hunks, d.removedChunkIds) === stagedText(hunks, removedChunkIds) && d.author === diff.author);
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
    return isFail(a) ? a : stageInTx(db, a, p);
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
    const names = db.live_chunks.map((c) => c.docName);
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
  const since = new Set(db.live_chunks.filter((c) => c.updatedAt > diff.uploadedAt).map((c) => c.docName));
  return [
    ...diff.hunks.filter((h) => h.oldChunkId).map((h) => ({ id: h.oldChunkId!, content: h.oldContent })),
    ...(diff.removedChunkIds ?? []).map((id) => ({ id, content: null })),
  ].some(({ id, content }) => {
    const current = db.live_chunks.find((c) => c.id === id);
    return !current || (content !== null && current.content !== content);
  }) || ( // replaced or withdrawn since: the draft does not list the unchanged sections, alone it is a fragment
    !!diff.replacesDoc && !db.live_chunks.some((c) => c.docName === diff.replacesDoc)
  ) || ( // staged as a new document, and a version of it went live since: both would be valid side by side
    !diff.replacesDoc && !diff.conflicts.some((c) => c.kind === "draft") && baseOf(db.live_chunks.filter((c) => since.has(c.docName)), diff.docName, diff.hunks.map((h) => h.newContent)) !== null
  ) || ( // the author and the CISO saw a diff against this very text; a second diff of the same document would mix with the first
    diff.base !== undefined && diff.base !== baseHash(db, diff.baseDocs ?? [])
  );
}

export function approveDiff(token: string | null, diffId: string, override: boolean, overrideReason = "", minRole = ""): Promise<R<{ merged: number; superseded: number; docName: string }>> {
  return transact((db) => {
    const a = authorize(db, token, "L3", "approve", diffId);
    if (isFail(a)) return a;
    const idx = db.staged_diffs.findIndex((d) => d.id === diffId && d.status === "pending");
    if (idx < 0) return fail(404, "NOT_FOUND", "Pending-Diff nicht gefunden.");
    const diff = db.staged_diffs[idx];
    if (isStale(db, diff)) {
      appendAudit(db, { actor: a.email, role: a.role, action: "MERGE_BLOCKED", target: diff.docName, status: "DENIED", detail: "Staging-Basis ist nicht mehr aktuell" });
      return fail(409, "STALE_DIFF", "Die Live-Version hat sich seit dem Staging geändert. Bitte erneut diffen.");
    }
    const ends = new Set([...(diff.removedChunkIds ?? []), ...diff.hunks.map((h) => h.oldChunkId)]);
    const ownDocs = new Set([diff.replacesDoc, ...db.live_chunks.filter((c) => ends.has(c.id)).map((c) => c.docName)]);
    if (db.live_chunks.some((c) => c.docName.toLowerCase() === diff.docName.toLowerCase() && !ownDocs.has(c.docName))) { // e.g. above the author's role, or a draft version
      appendAudit(db, { actor: a.email, role: a.role, action: "MERGE_BLOCKED", target: diff.docName, status: "DENIED", detail: "Staging-Basis ist nicht mehr aktuell" }); // L2 reads the log: it does not name the other document
      return fail(409, "NAME_TAKEN", `„${diff.docName}“ ist schon ein anderes gültiges Dokument. Bitte unter einem anderen Namen oder als dessen neue Version einreichen.`);
    }
    // documents imported together saw no live text to compare with: check against what went live since (mirrors approval_conflicts in engine/staging.py)
    const known = new Set([...diff.conflicts.map((c) => c.chunkId), ...(diff.removedChunkIds ?? [])]);
    const own = new Set([diff.replacesDoc, ...diff.hunks.map((h) => h.oldDocName)].filter((x): x is string => !!x));
    const found = new Map<string, Conflict>();
    for (const h of diff.hunks) // against every role: only L3 approves, and the snapshot hides conflicts with clauses above the reader's role
      for (const c of detectConflicts(db, h.newContent, [...known], own, "", ROLE_RANK.L3))
        if (!found.has(c.chunkId) || found.get(c.chunkId)!.similarity < c.similarity) found.set(c.chunkId, { ...c, hunkId: h.id });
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
    const stagedRole = diff.hunks.map((h) => h.minRole).reduce<Role>((x, y) => (ROLE_RANK[y] > ROLE_RANK[x] ? y : x), "L1");
    if (minRole && minRole !== stagedRole) {
      if (!Object.hasOwn(ROLE_RANK, minRole)) return fail(400, "BAD_ROLE", "Ungültige Min-Role.");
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
      const floor = withdrawn(db).filter((w) => sameSeries(w.docName, diff.docName) || sameWords(w.docName, diff.docName)).reduce<Role>((r, w) => (ROLE_RANK[w.role] > ROLE_RANK[r] ? w.role : r), "L1");
      if (ROLE_RANK[lowest] < ROLE_RANK[floor]) {
        if (overrideNote.length < 10)
          return fail(400, "ROLE_REASON_REQUIRED", `Ein zurückgezogenes Dokument dieses Namens war bis ${floor} geschützt: Leserolle ${floor} wählen oder die niedrigere begründen (mind. 10 Zeichen).`);
        roleNote += `; Leserolle ${lowest} trotz zurückgezogener Fassung bis ${floor} (Begründung: ${overrideNote})`;
      }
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
    appendAudit(db, { actor: a.email, role: a.role, action: "APPROVED_AND_MERGED", target: diff.docName, status: "SUCCESS", detail: `${diff.hunks.length} Abschnitt(e) live, ${superseded} ersetzt; ${resolution}${roleNote}${oldVersion}${unchangedLive ? `; Bestand ${liveHash(db)}` : ""}` });
    return { ok: true as const, merged: diff.hunks.length, superseded, docName: diff.docName };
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
