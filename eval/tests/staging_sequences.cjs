// Random sequences of submit, change, drop, rename, withdraw and approve against the real Node staging code (src/lib/db/staging.ts).
// After every approval the live text must be exactly the submitted version, and no other document may have changed.
// With a Python interpreter, each step runs in one of the two engines at random, all on one database.
// Usage: node staging_sequences.cjs [sequences] [seed] [python]   (called by test_production_start.py)
const assert = require("assert"), fs = require("fs"), os = require("os"), path = require("path");
const ROOT = path.join(__dirname, "../..");
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "sequences-"));
process.on("exit", () => fs.rmSync(TMP, { recursive: true, force: true }));
process.env.POCKET_CISO_DATA_DIR = path.join(TMP, "data");
process.env.WATCHED_INBOX_DIR = path.join(TMP, "inbox");
fs.symlinkSync(path.join(ROOT, "node_modules"), path.join(TMP, "node_modules"));
require("child_process").execFileSync(process.execPath, [path.join(ROOT, "node_modules/typescript/bin/tsc"), path.join(ROOT, "src/lib/db/index.ts"),
  "--ignoreConfig", "--outDir", path.join(TMP, "js"), "--rootDir", path.join(ROOT, "src/lib"), "--module", "commonjs", "--moduleResolution", "bundler", "--target", "es2022", "--esModuleInterop", "--skipLibCheck", "--types", "node"], { cwd: ROOT, stdio: "inherit" });
const lib = (name) => require(path.join(TMP, "js/db", `${name}.js`));

let db; // memory instead of the file, and the role itself as the token; everything else is the real code
const store = lib("store"), auth = lib("auth");
store.transact = async (fn) => fn(db);
auth.authorize = auth.actorFor = (_db, role) => ({ email: `${role}@test`, role });
lib("credentials").authSecret = () => "pocket-ciso-eval-secret-0123456789abcdef"; // as in helpers.py
const { stageDocument, stagePolicy, approveDiff, decideReplacement, rejectDiff, baseHash } = lib("staging");
const { withdrawDocument } = lib("history");
const { getSnapshot, exportReport } = lib("report");
const { chunkDocument } = lib("chunk");

let python = null; // the Python engine, same calls and results as the three functions of Node
if (process.argv[4]) {
  const child = require("child_process").spawn(process.argv[4], [path.join(__dirname, "staging_worker.py")], { stdio: ["pipe", "pipe", "inherit"] });
  const lines = require("readline").createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  python = async (op, role, args) => {
    child.stdin.write(`${JSON.stringify({ db, op, role, args })}\n`);
    const { value, done } = await lines.next();
    if (done) throw new Error("the Python engine ended");
    const res = JSON.parse(value);
    db = res.db;
    return res.out;
  };
  python.end = () => child.stdin.end();
}
const node = {
  stage: (role, a) => stageDocument(role, { docName: a.doc_name, title: "", text: a.text, minRole: a.min_role, replaces: a.replaces }),
  paste: (role, a) => stagePolicy(role, { title: a.title, targetDoc: a.target_doc, newText: a.new_text, minRole: a.min_role }),
  approve: (role, a) => approveDiff(role, a.diff_id, a.override, a.override_reason),
  decide: (role, a) => decideReplacement(role, a.diff_id, a.replaces, a.beside),
};

const SEQUENCES = Number(process.argv[2] ?? 300), SEED = Number(process.argv[3] ?? 1);
const NAMES = ["Hausordnung.md", "Hausordnung_v2.md", "Hausordnung_v3.md", "Hausordnung_Lager.md", "Lager.md", "Zutritt_2025.md", "Zutritt_2026.md", "Policy_v1.md", "Policy_v2.md", "Passwort-Richtlinie.md", "Passwort-Handbuch.md", "ZUTRITT_2026.md"];
const TOPICS = [
  ["Tresor", "Der Tresor wird nach # Minuten automatisch verschlossen."], ["Besuch", "Besucher warten höchstens # Minuten am Empfang."],
  ["Drohnen", "Drohnenflüge über dem Gelände sind verboten."], ["Schlüssel", "Verlorene Schlüssel werden binnen # Stunden gemeldet."],
  ["Lager", "Gabelstapler fahren in der Halle im Schritttempo."], ["Parken", "Fahrräder stehen ausschließlich im überdachten Hof."],
  ["Kantine", "Speisen werden nur in der Kantine verzehrt."], ["Protokoll", "Protokolle der Schleuse bleiben # Tage im Archiv."],
];
const key = (section, content) => `${section.replace(/^§\S+\s*/, "")}|${content}`; // the number alone is no change
const keys = (chunks) => chunks.map((c) => key(c.section, c.content)).sort();
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const liveDocs = () => {
  const docs = {};
  for (const { facts, factsVersion, lex, ...c } of db.live_chunks) (docs[c.docName] ??= []).push(c); // Python adds what it derives from the text
  return docs;
};

async function sequence(seed, stats) {
  let s = seed * 2654435761 >>> 0;
  const rnd = (n) => { s = (s + 0x6d2b79f5) >>> 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) % n; };
  const pick = (xs) => xs[rnd(xs.length)];
  const text = (parts) => parts.map(([head, body], i) => `## §${i + 1} ${head}\n${body}\n`).join("\n");
  const part = () => { const [head, body] = pick(TOPICS); return [head, body.replace("#", String(5 + rnd(5) * 7))]; };
  let engine = "";
  const run = (op, role, args) => { engine = python && rnd(2) ? "Python" : "Node"; return engine === "Python" ? python(op, role, args) : node[op](role, args); };
  const seen = {}; // what each diff was made from
  const log = [];
  db = emptyDb();
  let last = [part(), part(), part()];
  for (let step = 0; step < 14; step++) {
    const docs = liveDocs();
    const op = rnd(12);
    if (op < 6) {
      const from = Object.keys(docs).length && rnd(4) ? pick(Object.keys(docs)) : null; // mostly a version of something in force
      let parts = from ? docs[from].map((c) => [c.section.replace(/^§\S+\s*/, ""), c.content]) : rnd(2) ? last : Array.from({ length: 1 + rnd(4) }, part);
      for (let n = rnd(3); n >= 0; n--) {
        const how = rnd(4);
        if (how === 0 && parts.length > 1) parts = parts.filter((_, i) => i !== n % parts.length);
        else if (how === 1) parts = [...parts, part()];
        else if (how === 2) parts = parts.map((x, i) => (i === n % parts.length ? part() : x));
      }
      last = parts;
      const name = from && rnd(3) ? from : pick(NAMES);
      const replaces = from && !rnd(5) ? from : null;
      const role = pick(["L2", "L3", "L3"]);
      const minRole = role === "L3" ? pick(["L1", "L1", "L3"]) : pick(["L1", "L2"]);
      const partial = from && !rnd(5);
      const out = partial
        ? await run("paste", role, { title: "Test", target_doc: from, new_text: text([part()]), min_role: minRole })
        : await run("stage", role, { doc_name: name, text: text(parts), min_role: minRole, replaces });
      stats[out.ok ? "staged" : out.code] = (stats[out.ok ? "staged" : out.code] ?? 0) + 1;
      if (out.ok) {
        seen[out.diff.id] ??= { minRole, chunks: partial ? null : keys(chunkDocument(text(parts)).chunks), docs, role, replaces: partial ? from : replaces };
        log.push(`${engine}: ${role} submits ${out.diff.docName} ${partial ? "(clause)" : JSON.stringify(parts.map((p) => p.join(": ")))}${replaces ? ` for ${replaces}` : ""} as ${minRole} → ${out.diff.id}, replaces ${out.diff.replacesDoc}`);
      }
    } else if (op < 7 && Object.keys(docs).length) {
      const name = pick(Object.keys(docs));
      await withdrawDocument("L3", name, "Ersatzlos gestrichen");
      log.push(`withdraw ${name}`);
    } else if (db.staged_diffs.some((d) => d.status === "pending")) {
      const { id } = pick(db.staged_diffs.filter((d) => d.status === "pending"));
      const get = () => db.staged_diffs.find((d) => d.id === id);
      const decide = async (names) => {
        const replaces = rnd(3) ? null : pick(names), ok = (await run("decide", "L3", { diff_id: id, replaces, beside: names })).ok;
        if (ok) Object.assign(seen[id], { decided: true, shown: names });
        log.push(`${engine}: L3 decides ${id} ${replaces ? `replaces ${replaces}` : "stands beside"} ${names} → ${ok}`);
      };
      if (!rnd(8) && Object.keys(docs).length) await decide(Object.keys(docs)); // unasked, any document
      const diff = structuredClone(get());
      let out;
      for (let i = 0; i < 4 && get(); i++) {
        if (out?.code === "REPLACEMENT_UNDECIDED") await decide(get().similarDocs), Object.assign(diff, structuredClone(get()));
        out = await run("approve", "L3", { diff_id: diff.id, override: true, override_reason: "für den Test freigegeben" });
      }
      // each engine may add conflicts once; similar documents need a decision
      const merged = !db.staged_diffs.some((d) => d.id === diff.id);
      stats[merged ? "approved" : `approve ${out.code}`] = (stats[merged ? "approved" : `approve ${out.code}`] ?? 0) + 1;
      if (!merged) {
        if (!same(docs, liveDocs())) return { why: "a refused approval changed the live text", log };
        if (rnd(2)) await rejectDiff("L3", diff.id, "veraltet");
        continue;
      }
      log.push(`${engine}: approve ${diff.id}`);
      const now = liveDocs(), was = seen[diff.id], old = diff.replacesDoc;
      const base = old ? docs[old] ?? [] : [];
      const hidden = was.role === "L2" && !was.decided ? base.filter((c) => c.minRole === "L3") : []; // the author did not see them: they stay
      const got = keys(now[diff.docName] ?? []);
      if (was.chunks && !same(got, [...was.chunks, ...keys(hidden)].sort())) return { why: `${diff.docName} is not the submitted version: ${JSON.stringify(got)}`, log };
      const kept = new Set([...hidden, ...(was.chunks ? [] : base)].map((c) => c.id));
      const roles = now[diff.docName].filter((c) => !kept.has(c.id) && c.minRole !== was.minRole);
      if (roles.length) return { why: `${diff.docName} has a reading role nobody chose: ${roles[0].section} ${roles[0].minRole} instead of ${was.minRole}`, log };
      if (!was.chunks) { // a clause: the rest of the document as its author saw it
        const gone = new Set(diff.hunks.map((h) => h.oldChunkId));
        const want = [...base.filter((c) => !gone.has(c.id)).map((c) => key(c.section, c.content)), ...diff.hunks.map((h) => key(h.section, h.newContent))].sort();
        if (!same(got, want)) return { why: `${diff.docName} is not the document plus the clause: ${JSON.stringify(got)}`, log };
      }
      for (const name of new Set([...Object.keys(docs), ...Object.keys(now)])) {
        if (name === diff.docName) continue;
        if (name === old ? now[name] : !same(docs[name], now[name])) return { why: `${name} changed with the approval of ${diff.docName}`, log };
      }
      if (docs[diff.docName] && old !== diff.docName) return { why: `${diff.docName} was overwritten, nobody was told`, log };
      const version = (n) => n.toLowerCase().replace(/_v\d+(?=\.)/, "").replace(/_\d{4}(?=\.)/, "");
      const update = old?.toLowerCase() === diff.docName.toLowerCase();
      if (old && !update && !was.replaces && !was.decided) return { why: `${diff.docName} replaced ${old}, nobody decided that`, log };
      const unasked = update ? null : Object.keys(docs).find((n) => n !== old && !was.shown?.includes(n) && version(n) === version(diff.docName));
      if (unasked) return { why: `${diff.docName} stands beside ${unasked}, nobody was asked`, log };
    }
  }
  return null;
}

const emptyDb = () => ({ meta: { liveVersion: 1, nextTicket: 1, nextAudit: 1, seededAt: "", ingestedFiles: {} }, users: ["L1", "L2", "L3"].map((role) => ({ email: `${role}@test`, role, clearance: role, requiresPassword: role !== "L1", passwordHash: null })), live_chunks: [], staged_diffs: [], audit_logs: [], tickets: [] });

const text = (topics) => topics.map(([head, body], i) => `## §${i + 1} ${head}\n${body}\n`).join("\n");
const live = async (docName, minRole, body) => {
  const { diff } = await stageDocument("L3", { docName, title: "", text: body, minRole });
  await decideReplacement("L3", diff.id, null, [...new Set(db.live_chunks.map((c) => c.docName))]);
  assert.equal((await approveDiff("L3", diff.id, true, "für den Test freigegeben")).ok, true);
};

// Three rules named "Richtlinie_NN" are three documents, "Zutritt_v2" may follow "Zutritt_v1": only L3 can tell.
async function replacement() {
  const rows = () => db.live_chunks.map((c) => `${c.docName}: ${c.content}`).sort();
  db = emptyDb();
  await live("Richtlinie_01.md", "L1", text(TOPICS.slice(0, 3)));
  const { diff } = await stageDocument("L3", { docName: "Richtlinie_02.md", title: "", text: text([TOPICS[0], TOPICS[3]]), minRole: "L1" });
  const now = () => db.staged_diffs.find((d) => d.id === diff.id);
  const ids = now().hunks.map((h) => h.id), before = rows();
  assert.equal(diff.replacesDoc, null);
  assert.equal((await approveDiff("L3", diff.id, true, "für den Test freigegeben")).code, "REPLACEMENT_UNDECIDED"); // also with an override
  assert.deepEqual([rows(), now().similarDocs], [before, ["Richtlinie_01.md"]]);
  assert.equal((await decideReplacement("L3", diff.id, "Fehlt.md", [])).code, "REPLACES_NOT_FOUND");
  await decideReplacement("L3", diff.id, "Richtlinie_01.md", ["Richtlinie_01.md"]);
  assert.deepEqual([now().replacement, now().hunks.map((h) => h.id), now().removedChunkIds.length], ["replaces", [ids[1]], 1]); // the shared section stays, one ends
  await decideReplacement("L3", diff.id, "", ["Richtlinie_01.md"]); // until the approval it can be changed; "" = null
  assert.deepEqual([now().replacement, now().replacesDoc, now().hunks.map((h) => h.id), now().removedChunkIds], ["own", null, ids, []]);
  await live("Richtlinie_03.md", "L1", text(TOPICS.slice(5, 6)));
  assert.equal((await approveDiff("L3", diff.id, true, "für den Test freigegeben")).code, "REPLACEMENT_UNDECIDED"); // came into force since: not shown yet
  await decideReplacement("L3", diff.id, null, ["Richtlinie_01.md", "Richtlinie_03.md"]);
  assert.equal((await approveDiff("L3", diff.id, true, "für den Test freigegeben")).ok, true);
  assert.equal(new Set(db.live_chunks.map((c) => c.docName)).size, 3);
  const { diff: update } = await stageDocument("L3", { docName: "Richtlinie_02.md", title: "", text: text(TOPICS.slice(2, 3)), minRole: "L1" });
  assert.equal((await approveDiff("L3", update.id, true, "für den Test freigegeben")).ok, true); // same name: no question

  // the text of an L3 document under another name: below L3 only with a reason
  db = emptyDb();
  await live("Vorstand.md", "L3", text(TOPICS.slice(2, 5)));
  const { diff: copy } = await stageDocument("L3", { docName: "Aushang.md", title: "", text: text(TOPICS.slice(2, 4)), minRole: "L1" });
  await decideReplacement("L3", copy.id, null, ["Vorstand.md"]);
  assert.equal((await approveDiff("L3", copy.id, false)).code, "ROLE_REASON_REQUIRED");
  assert.equal((await approveDiff("L3", copy.id, false, "Der Vorstand gibt es frei")).ok, true);
}

// L3 decides with its own eyes; the L2 author learns nothing from it: same draft, no names, no numbers.
async function hiddenFromL2() {
  const [shown, secret] = [text(TOPICS.slice(0, 2)), text([["Archiv", "Postfächer werden 10 Jahre archiviert."], ["Tresor", "Der Tresor wird nach 99 Minuten automatisch verschlossen."]])];
  for (const partly of [false, true]) for (const [docName, body] of [["Zutritt_v2.md", shown], ["Zutritt_v2.md", "Besucher warten höchstens 12 Minuten am Empfang.\n"]]) {
    db = emptyDb();
    await live("Zutritt_v1.md", "L3", secret);
    if (partly) db.live_chunks[0].minRole = "L1";
    await live("Zutritt_v0.md", "L3", text(TOPICS.slice(5, 7)));
    const logs = db.audit_logs.length;
    const send = () => stageDocument("L2", { docName, title: "", text: body, minRole: "L2" });
    const { diff } = await send();
    const seen = async () => { const { diffs } = await getSnapshot("L2"); return diffs.filter((d) => d.id === diff.id).map(({ summary, ...d }) => d); };
    const before = await seen();
    assert.equal(before.length, 1);
    await approveDiff("L3", diff.id, true, "für den Test freigegeben");
    const { diffs: [d3] } = await getSnapshot("L3");
    assert.deepEqual([d3.similarDocs, d3.submitted], [["Zutritt_v0.md", "Zutritt_v1.md"], undefined]);
    assert.deepEqual(await seen(), before);
    for (const replaces of ["Zutritt_v1.md", null, "Zutritt_v0.md"]) {
      await decideReplacement("L3", diff.id, replaces, d3.similarDocs);
      const all = JSON.stringify([await seen(), (await getSnapshot("L2")).diffs, db.audit_logs.slice(logs), await send()]);
      assert.deepEqual(await seen(), before);
      assert.ok(!/Zutritt_v[01]|10 Jahre|99 Minuten|entfallen|submitted|ownBeside|similarDocs/.test(all), all);
      for (const role of ["L2", "L3"]) assert.ok(!/submitted|similarDocs|ownBeside/.test(JSON.stringify(await exportReport(role))));
      db.staged_diffs = db.staged_diffs.filter((d) => d.id === diff.id); // the second submission
    }
  }
}

// Both engines write and check `base` in the same database: this value is also a test of the Python engine.
function sharedHash() {
  const n = "Prüf „Ä“.md";
  const live_chunks = [["chk-b2", n, "§2 Größe", "L3", "Zeile 1\nZeile \"2\"\t\\ Ende\u2028\u0001\u007f \ud800 😀"], ["chk-a1", n, "§1 Übung", "L1", "Schlüssel übergeben."], ["chk-c3", "Andere.md", "§1", "L1", "x"]]
    .map(([id, docName, section, minRole, content]) => ({ id, docName, section, minRole, content }));
  assert.equal(baseHash({ live_chunks }, [n]), "88b0d5c9a9ab70b28a98c636ec1ee07d30cd8e6b34d08b5afd6f603d04557d19");
}

// Same cases as in test_consistency.py, there for the Python engine.
async function asInPython() {
  const go = async (docs) => { db = emptyDb(); for (const [docName, minRole, text] of docs) { const { diff } = await stageDocument("L3", { docName, title: "", text, minRole }); await approveDiff("L3", diff.id, true, "für den Test freigegeben"); } };
  const send = (role, docName, text) => stageDocument(role, { docName, title: "", text, minRole: "L1" });
  const one = "## §1 Geltung\nDie Regel gilt für alle.\n", two = "## §2 Weitergabe\nWeitergabe ist erlaubt.\n", other = "## §9 Lager\nPaletten stehen in Halle vier.\n";

  await go([["Mail.md", "L1", one + two]]);
  assert.equal((await send("L3", "Mail_Auszug.md", one)).diff.replacesDoc, null); // a similar name alone ends nothing
  assert.equal((await send("L3", "Mail.md", one)).diff.removedChunkIds.length, 1);
  assert.equal((await send("L3", "Mail.md", `Status: Entwurf\n\n${other}`)).code, "NAME_TAKEN"); // a draft never replaces the released one
  const archive = (years) => `## §2 Archiv\nPostfächer werden ${years} Jahre archiviert.\n`; // L3 text the author does not see
  await go([["Mail.md", "L1", one]]);
  db.live_chunks.push({ ...db.live_chunks[0], id: "chk-l3", section: "§2 Archiv", content: "Postfächer werden 10 Jahre archiviert.", minRole: "L3" });
  const { diff: mail } = await send("L2", "Mail.md", one + archive(5));
  assert.deepEqual([mail.replacesDoc, mail.conflicts], ["Mail.md", []]);
  const release = () => approveDiff("L3", mail.id, true, "geprüft und gewollt");
  assert.equal((await release()).code, "CONFLICTS_ADDED");
  assert.deepEqual(db.staged_diffs.find((d) => d.id === mail.id).conflicts.map((c) => [c.chunkId, c.minRole]), [["chk-l3", "L3"]]);
  assert.deepEqual((await send("L2", "Mail.md", one + archive(5))).diff.conflicts, []); // handed in again: still nothing about it
  assert.equal((await release()).ok, true); // said once

  await go([["Vorstand_Reisen.md", "L3", one]]);
  assert.equal((await stagePolicy("L2", { title: "Regel", targetDoc: "vorstand_reisen.md", newText: "Anhänge sind verboten.", minRole: "L1" })).diff.replacesDoc, null);

  // a file under the name of another document fails once; its outdated draft goes, drafts of people stay
  const { syncWatchedInbox } = lib("inbox");
  fs.mkdirSync(process.env.WATCHED_INBOX_DIR);
  await go([]);
  fs.writeFileSync(path.join(process.env.WATCHED_INBOX_DIR, "Mail.md"), `Status: Entwurf\n\n${other}`);
  assert.equal((await syncWatchedInbox("L3")).report.staged.length, 1);
  const { diff } = await send("L3", "Mail.md", one);
  const person = (await send("L3", "Mail.md", one + two)).diff.id;
  await approveDiff("L3", diff.id, true, "geprüft und gewollt");
  assert.equal((await syncWatchedInbox("L3")).report.failed.length, 1);
  assert.deepEqual(db.staged_diffs.map((d) => d.id), [person]);
  await rejectDiff("L3", person, "veraltet");
  for (let i = 0; i < 2; i++) assert.equal((await syncWatchedInbox("L3")).report.failed.length, 1);
  assert.equal(db.audit_logs.filter((a) => a.action === "INBOX_FAILED").length, 1);
}

(async () => {
  sharedHash();
  await replacement();
  await hiddenFromL2();
  await asInPython();


  const stats = {}, kinds = {};
  let first = null, bad = 0;
  for (let i = 0; i < SEQUENCES; i++) {
    const v = await sequence(SEED * 100_000 + i, stats);
    if (!v) continue;
    bad++;
    const kind = v.why.replace(/[\w-]+\.md/g, "X").replace(/: .*/, "");
    kinds[kind] = (kinds[kind] ?? 0) + 1;
    if (!first || v.log.length < first.log.length) first = v;
  }
  python?.end();
  console.log(JSON.stringify({ sequences: SEQUENCES, violations: bad, kinds, stats, shortest: first }, null, 1));
  process.exitCode = bad ? 1 : 0;
})();
