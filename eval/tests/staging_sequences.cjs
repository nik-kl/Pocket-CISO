// Random sequences of submit, change, drop, rename, withdraw and approve against the real Node staging code (src/lib/db/staging.ts).
// After every approval the live text must be exactly the submitted version, and no other document may have changed.
// Usage: node staging_sequences.cjs [sequences] [seed]   (called by test_production_start.py)
const assert = require("assert"), fs = require("fs"), os = require("os"), path = require("path");
const ROOT = path.join(__dirname, "../..");
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "sequences-"));
process.on("exit", () => fs.rmSync(TMP, { recursive: true, force: true }));
process.env.POCKET_CISO_DATA_DIR = path.join(TMP, "data");
fs.symlinkSync(path.join(ROOT, "node_modules"), path.join(TMP, "node_modules"));
require("child_process").execFileSync(process.execPath, [path.join(ROOT, "node_modules/typescript/bin/tsc"), path.join(ROOT, "src/lib/db/index.ts"),
  "--ignoreConfig", "--outDir", path.join(TMP, "js"), "--rootDir", path.join(ROOT, "src/lib"), "--module", "commonjs", "--moduleResolution", "bundler", "--target", "es2022", "--esModuleInterop", "--skipLibCheck", "--types", "node"], { cwd: ROOT, stdio: "inherit" });
const lib = (name) => require(path.join(TMP, "js/db", `${name}.js`));

let db; // memory instead of the file, and the role itself as the token; everything else is the real code
const store = lib("store"), auth = lib("auth");
store.transact = async (fn) => fn(db);
auth.authorize = (_db, role) => ({ email: `${role}@test`, role });
lib("credentials").authSecret = () => "x".repeat(64);
const { stageDocument, stagePolicy, approveDiff, rejectDiff, baseHash } = lib("staging");
const { withdrawDocument } = lib("history");
const { chunkDocument } = lib("chunk");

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
  for (const c of db.live_chunks) (docs[c.docName] ??= []).push(c);
  return docs;
};
const wordless = (chunks) => new Set(chunks.map((c) => c.content.replace(/\d+/g, "#")));

async function sequence(seed, stats) {
  let s = seed * 2654435761 >>> 0;
  const rnd = (n) => { s = (s + 0x6d2b79f5) >>> 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) % n; };
  const pick = (xs) => xs[rnd(xs.length)];
  const text = (parts) => parts.map(([head, body], i) => `## §${i + 1} ${head}\n${body}\n`).join("\n");
  const part = () => { const [head, body] = pick(TOPICS); return [head, body.replace("#", String(5 + rnd(5) * 7))]; };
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
        ? await stagePolicy(role, { title: "Test", targetDoc: from, newText: text([part()]), minRole })
        : await stageDocument(role, { docName: name, title: "", text: text(parts), minRole, replaces });
      stats[out.ok ? "staged" : out.code] = (stats[out.ok ? "staged" : out.code] ?? 0) + 1;
      if (out.ok) {
        seen[out.diff.id] ??= { minRole, chunks: partial ? null : keys(chunkDocument(text(parts)).chunks), docs, role, replaces: partial ? from : replaces };
        log.push(`${role} submits ${out.diff.docName} ${partial ? "(clause)" : JSON.stringify(parts.map((p) => p.join(": ")))}${replaces ? ` for ${replaces}` : ""} as ${minRole} → ${out.diff.id}, replaces ${out.diff.replacesDoc}`);
      }
    } else if (op < 7 && Object.keys(docs).length) {
      const name = pick(Object.keys(docs));
      await withdrawDocument("L3", name, "Ersatzlos gestrichen");
      log.push(`withdraw ${name}`);
    } else if (db.staged_diffs.some((d) => d.status === "pending")) {
      const diff = structuredClone(pick(db.staged_diffs.filter((d) => d.status === "pending")));
      let out;
      for (let i = 0; i < 2; i++) out = await approveDiff("L3", diff.id, true, "für den Test freigegeben");
      // the second call shows conflicts found by the first; after a success it is a NOT_FOUND
      const merged = !db.staged_diffs.some((d) => d.id === diff.id);
      stats[merged ? "approved" : `approve ${out.code}`] = (stats[merged ? "approved" : `approve ${out.code}`] ?? 0) + 1;
      if (!merged) {
        if (!same(docs, liveDocs())) return { why: "a refused approval changed the live text", log };
        if (rnd(2)) await rejectDiff("L3", diff.id, "veraltet");
        continue;
      }
      log.push(`approve ${diff.id}`);
      const now = liveDocs(), was = seen[diff.id], old = diff.replacesDoc;
      const base = old ? was.docs[old] ?? [] : [];
      const hidden = was.role === "L2" ? base.filter((c) => c.minRole === "L3") : []; // the author did not see them: they stay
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
      if (old && !was.replaces && version(old) !== version(diff.docName)) {
        const mine = was.chunks.map((k) => k.slice(k.indexOf("|") + 1).replace(/\d+/g, "#"));
        if (![...wordless(base)].some((x) => mine.includes(x))) return { why: `${diff.docName} replaced ${old}, whose text it does not contain`, log };
      }
    }
  }
  return null;
}

const emptyDb = () => ({ meta: { liveVersion: 1, nextTicket: 1, nextAudit: 1, seededAt: "", ingestedFiles: {} }, users: [], live_chunks: [], staged_diffs: [], audit_logs: [], tickets: [] });

// One section copied from an L3 document under a similar name: another document, but the text is still protected.
async function copiedText() {
  db = emptyDb();
  const text = (topics) => topics.map(([head, body], i) => `## §${i + 1} ${head}\n${body}\n`).join("\n");
  const l3 = await stageDocument("L3", { docName: "Hausordnung.md", title: "", text: text(TOPICS), minRole: "L3" });
  assert.equal((await approveDiff("L3", l3.diff.id, false)).ok, true);
  const { diff } = await stageDocument("L3", { docName: "Hausordnung_Lager.md", title: "", text: text(TOPICS.slice(4, 5)), minRole: "L1" });
  assert.deepEqual([diff.replacesDoc, diff.removedChunkIds, diff.conflicts.map((c) => c.kind)], [null, [], ["downgrade"]]);
  assert.ok(!diff.summary.includes("Hausordnung.md")); // L2 may read the summary, not the L3 document
  const { diff: hidden } = await stageDocument("L2", { docName: "Hausordnung.md", title: "", text: text(TOPICS.slice(4, 5)), minRole: "L1" });
  assert.ok(!JSON.stringify(hidden).includes('"L3"')); // the author learns nothing about it
  assert.equal((await approveDiff("L3", hidden.id, true, "für den Test freigegeben")).code, "NAME_TAKEN");
  assert.equal(db.live_chunks.length, TOPICS.length);
}

// Both engines write and check `base` in the same database: this value is also a test of the Python engine.
function sharedHash() {
  const n = "Prüf „Ä“.md";
  const live_chunks = [["chk-b2", n, "§2 Größe", "L3", "Zeile 1\nZeile \"2\"\t\\ Ende\u2028\u0001\u007f \ud800 😀"], ["chk-a1", n, "§1 Übung", "L1", "Schlüssel übergeben."], ["chk-c3", "Andere.md", "§1", "L1", "x"]]
    .map(([id, docName, section, minRole, content]) => ({ id, docName, section, minRole, content }));
  assert.equal(baseHash({ live_chunks }, [n]), "88b0d5c9a9ab70b28a98c636ec1ee07d30cd8e6b34d08b5afd6f603d04557d19");
}

// A version above the author's role went live: the author learns nothing, but a new submission is not the outdated diff again.
async function resubmitted() {
  db = emptyDb();
  const send = (role, minRole, body) => stageDocument(role, { docName: "Tresor_v1.md", title: "", text: `## §1 Tresor\n${body}\n`, minRole });
  const mine = await send("L2", "L2", "Der Tresor bleibt nachts verschlossen.");
  const other = await stageDocument("L3", { docName: "Tresor_v2.md", title: "", text: "## §1 Tresor\nDer Tresor wird nur zu zweit geöffnet.\n", minRole: "L3" });
  await new Promise((r) => setTimeout(r, 5));
  assert.equal((await approveDiff("L3", other.diff.id, true, "für den Test freigegeben")).ok, true);
  assert.equal((await approveDiff("L3", mine.diff.id, true, "für den Test freigegeben")).code, "STALE_DIFF");
  assert.notEqual((await send("L2", "L2", "Der Tresor bleibt nachts verschlossen.")).diff.id, mine.diff.id);
}

(async () => {
  sharedHash();
  await copiedText();
  await resubmitted();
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
  console.log(JSON.stringify({ sequences: SEQUENCES, violations: bad, kinds, stats, shortest: first }, null, 1));
  process.exitCode = bad ? 1 : 0;
})();
