// Shared TypeScript contract (client + server) and the browser-side API client.
// Mirrors the future FastAPI response models. NEVER import server-only modules here.

/* ───────────────────────── Roles ───────────────────────── */

export type Role = "L1" | "L2" | "L3";

export const ROLE_RANK: Record<Role, number> = { L1: 1, L2: 2, L3: 3 };

// `group` = Enterprise Directory group (Entra ID / OIDC) that maps to the RBAC level in a production SSO setup.
export const ROLE_META: Record<Role, { id: string; sub: string; label: string; needsPassword: boolean }> = {
  L1: { id: "L1 · Mitarbeitende", sub: "Fragen stellen", label: "Mitarbeitende", needsPassword: false },
  L2: { id: "L2 · IT-Administration", sub: "Dokumente einreichen, Audit lesen", label: "IT-Administration", needsPassword: true },
  L3: { id: "L3 · CISO", sub: "Dokumente freigeben", label: "CISO", needsPassword: true },
};

export interface Session {
  role: Role;
  email: string;
  clearance: string;
  token: string | null;
}

export const L1_SESSION: Session = { role: "L1", email: "employee@company.at", clearance: "Employee", token: null };

/* ───────────────────────── Database entities ───────────────────────── */

export interface LiveChunk {
  id: string;
  docName: string;
  section: string;
  minRole: Role;
  content: string;
  updatedAt: string;
  sha256: string;
  approvedBy?: string;
  // Exact facts extracted by the Python engine at approval time (table cells, value sentences); absent for Node-side approvals.
  facts?: ChunkFact[];
  factsVersion?: number | string;
  instr?: string[]; // sentences the Python engine's judge model classified as instructions to an AI system at import: never shown
}

// A version that is no longer in force (action "history", L3 only).
export interface OldVersion {
  id: string; // SHA-256 of the archived file, named by the audit entry
  auditId: string;
  intact: boolean; // false = the file is missing or was changed; then only the audit entry is known
  docName: string;
  endedAt: string;
  endedBy: string;
  cause: "replaced" | "withdrawn";
  replacedBy: string | null;
  chunks?: LiveChunk[]; // absent in the list
}

export interface ChunkFact {
  span: number; // sentence index inside the chunk content
  subject: string; // first table cell, empty for value sentences
  attribute: string; // column header, empty for value sentences
  dim: string; // "time" (minutes) | unit name | "num"
  value: number;
  surface: string; // literal text, e.g. "2 Stunden"
}

export interface Conflict {
  id: string;
  chunkId: string;
  docName: string;
  section: string;
  minRole?: Role; // role of the quoted chunk at staging; absent in older diffs
  quote: string;
  message: string;
  similarity: number;
  severity: "high" | "medium";
  status: "open" | "ticket";
  ticketId: string | null;
  ticketResolved?: boolean;
  hunkId?: string; // the section of the draft that matches best; absent without a certain one, in older drafts, and when the reader may not see it
  verifiedBy?: "llm" | "rules" | "llm+rules";
  kind?: "draft" | "truncated" | "downgrade"; // not released, cut at the staging cap, or readable by a lower role than before: only an override with a reason releases it
}

export interface DiffHunk {
  id: string;
  section: string;
  minRole: Role;
  oldMinRole?: Role | null; // role that protects the replaced text; null = new document, absent in older diffs
  oldChunkId: string | null;
  oldDocName: string | null;
  oldSection: string | null;
  oldContent: string | null;
  newContent: string;
  instr?: string[]; // see LiveChunk.instr (set by the Python engine at staging)
}

/** The whole text as submitted: a draft is compared again when L3 decides what it replaces. The ids are those of the hunks. */
export interface Submitted {
  minRole: Role;
  partial: boolean; // pasted rule text: ends no other section
  sections: { id: string; section: string; content: string; instr?: string[] }[];
}

export interface StagedDiff {
  id: string;
  title: string;
  docName: string;
  replacesDoc: string | null;
  author: string;
  uploadedAt: string;
  summary: string;
  sha256: string;
  targetCollection: string;
  status: "pending" | "rejected";
  decidedAt: string | null;
  decidedBy: string | null;
  decisionNote: string | null;
  hunks: DiffHunk[];
  removedChunkIds?: string[];
  baseDocs?: string[]; // the document this draft replaces (none: new), and the hash of its live sections: another one at approval = stale
  base?: string;
  submitterRole?: Role; // sections of the document above this role were not visible when the draft was compared; L3 after a decision
  similarDocs?: string[]; // L3 only: live documents this draft may be a version of; L3 decides, or it is not released
  replacement?: "own" | "replaces"; // L3 only; missing: open
  ownBeside?: string[]; // L3 only: similar documents L3 leaves valid beside this one
  submitted?: Submitted; // in the store only, for a new comparison
  conflicts: Conflict[];
  removedLines?: number; // see StageStats
  scannedPages?: number[]; // PDF pages that are pictures: what they say is not in this draft
  struckText?: string[]; // struck-out text that was left out, shown to its author and L3
  crossedText?: string[]; // text with a line through it that may be no strike: it is part of the draft
}

export type AuditStatus = "SUCCESS" | "FAILED" | "DENIED" | "INFO";

export interface AuditLog {
  id: string;
  timestamp: string;
  actor: string;
  role: Role | "SYSTEM";
  action: string;
  target: string;
  status: AuditStatus;
  detail: string;
  prevHash: string;
  hash: string;
  v?: 2; // hash format: absent = legacy "|"-joined, 2 = JSON array (unambiguous)
}

export interface Ticket {
  id: string;
  type: "KNOWLEDGE_GAP" | "POLICY_SYNC";
  system: "intern" | "Jira" | "ServiceNow"; // "intern": kept here only, nothing is sent; the others are from older versions, which sent nothing either
  queue: string;
  title: string;
  description: string;
  targetDoc: string | null;
  minRole?: Role; // role of the clause a POLICY_SYNC ticket names or of the sources of a reported answer; absent in older tickets
  ref: string | null;
  createdBy: string;
  createdAt: string;
  status: "open" | "resolved";
  sha256?: string;
  slaDue?: string;
  resolvedAt?: string | null;
  resolvedBy?: string | null;
  resolutionNote?: string | null; // internal, also in the audit log
  receipts?: string[]; // SHA-256 of the receipts handed out with this ticket: who holds one may read status and reply
  reply?: string | null; // for the person who asked, written on purpose; readable without login
  answerId?: string; // the approved answer this question got, the current one after a change
}

/** Written and released by the CISO for exactly these questions. Shown while its source documents are unchanged; an entry is never edited, only ended. */
export interface ApprovedAnswer {
  id: string;
  questions: string[];
  answer: string;
  minRole: Role; // at least the role of every source; protects the questions too
  sources: { chunkId: string; docName: string; section: string }[];
  base: string; // hash of the source documents, all sections, as they were at release
  approvedAt: string;
  approvedBy: string;
  endedAt?: string;
  endedBy?: string;
  seal: string; // HMAC over the entry, also in the audit log
}

export type ApprovedAnswerView = Omit<ApprovedAnswer, "base" | "seal"> & { state: "valid" | "stale" | "ended" };

/** Two questions are the same only if they are equal but for case, spacing, invisible characters and the mark at the end. */
export const questionKey = (q: string) => q.normalize("NFC").replace(/\p{Cf}/gu, "").toLowerCase().replace(/\s+/g, " ").replace(/[\s?!.]+$/, "").trim();

/** What the holder of a receipt sees. Never the internal note, the sources or who worked on it. */
export interface TicketReply {
  receipts: string[]; // of those sent, the ones that belong to this ticket
  id: string;
  title: string;
  status: Ticket["status"];
  reply: string | null;
  ask?: string; // question with an approved answer everybody may read
}

/* ───────────────────────── API payloads ───────────────────────── */

export interface Snapshot {
  session: { role: Role; email: string; clearance: string };
  personalLogin: Role[]; // roles that log in with a personal account (e-mail) instead of the shared password
  demo: boolean; // demo mode: sample questions, password hint and reset are offered
  collection: string;
  liveVersion: number;
  pendingCount: number;
  totalChunks: number;
  chunks: LiveChunk[];
  lastReviews: Record<string, string> | null; // document → last release or confirmation (L2+)
  diffs: StagedDiff[] | null;
  audit: AuditLog[] | null;
  auditTotal?: number | null;
  tickets: Ticket[] | null;
  approvedAnswers: ApprovedAnswerView[] | null; // L3 only
  answeredQuestions: string[]; // with an approved answer this role gets
  integrity: { valid: boolean; entries: number; brokenAt: string | null } | null;
  backend: BackendStatus;
}

// "note" = statement about the answer itself (e.g. an unanswered part), never a claim from the documents.
export type AnswerSegment = { type: "text"; text: string } | { type: "note"; text: string } | { type: "cite"; chunkId: string; spanId?: string };

export interface LatencyMs {
  rewrite?: number; // local engine only; the Python engine splits questions by rules (no rewrite stage)
  rbac: number;
  retrieval: number;
  generation?: number;
  nli?: number;
  total: number;
}

export interface QueryResult {
  kind: "answer" | "search" | "fallback" | "denied";
  requiredRole: Role | null;
  segments: AnswerSegment[];
  hits?: { chunkId: string; docName: string; section: string; content: string }[]; // kind "search": no answer, RBAC-filtered spans
  citations: Record<string, LiveChunk>;
  approved?: { by: string; at: string }; // released by the CISO, no search and no model
  scores?: Record<string, number>;
  trace: {
    original: string;
    rewrite: string;
    rbacFilter: string;
    searched: number;
    total: number;
    nliVerified: boolean;
    temperature: number;
    confidence: number; // = retrievalScore (kept for compatibility; not a probability)
    topScore?: number;
    retrievalScore?: number; // raw cosine of the best chunk (Python) or query-term coverage (local engine)
    lexicalSupport?: number; // share of question terms found in the best chunk
    verification?: "lexical-nli" | "extractive" | "none"; // what actually checked the answer
    latencyMs?: LatencyMs;
    engineMode?: string;
    rewriteBy?: string;
    answerBy?: string;
    contradiction?: boolean;
    retrievalCached?: boolean;
    overloaded?: boolean; // the model was busy: no answer was checked (a "note" segment says so)
    parts?: { text: string; answered: boolean; coverage: number; reason: string; features?: Record<string, unknown> | null }[];
    sentences?: { text: string; source: string; verified: boolean; problems: string[] }[]; // span verifier per answer sentence
  };
}

// Two-stage answers, stage 1 (query_fast): verbatim source sentences with a highlighted key sentence, no LLM. null = no stage 1
// (local engine: stage 2 answers directly).
export interface FastHit {
  chunkId: string;
  docName: string;
  section: string;
  sentences: string[];
  key: number; // index of the key sentence in `sentences`
  keySentence: string;
  content: string;
  source: "definition" | "window" | "ranked";
  coverage: number;
  dense: number | null;
}

export interface FastResult {
  hits: FastHit[];
  citations: Record<string, LiveChunk>;
  trace: {
    rbacFilter: string;
    searched: number;
    total: number;
    injectionRemoved: boolean;
    engineMode: string;
    latencyMs: { rbac: number; retrieval: number; total: number };
    retrievalScore: number;
    lexicalSupport: number;
    parts: { text: string; kind: "value" | "who" | "definition" | "other"; arg: string | null; coverage: number; lexicalOk: boolean; densePath: boolean; contradiction: boolean }[];
  };
}

export interface BackendStatus {
  mode: "python" | "fallback";
  ollama: boolean;
  llmModel: string | null;
  embedModel: string | null;
  vectorCount: number | null;
  engineMode: string;
}

export const FALLBACK_BACKEND: BackendStatus = { mode: "fallback", ollama: false, llmModel: null, embedModel: null, vectorCount: null, engineMode: "Local Fallback Engine (keyword)" };

export interface StageStats {
  chunks: number;
  changed: number;
  unchanged: number;
  conflicts: number;
  engineMode: string;
  latencyMs: Record<string, number>;
  truncatedFrom?: number; // chunk count before the staging cap cut the document
  removedLines?: number; // running headers, footers and table of contents left out of the sections (Python engine)
}

// Result of a watched-inbox scan (Zero-Touch connector, Pipeline A).
export interface SyncReport {
  inbox: string;
  scanned: number;
  staged: { file: string; diffId: string; conflicts: number; truncated?: string; removedLines?: number }[];
  skipped: { file: string; reason: string }[];
  failed: { file: string; error: string }[];
  engineMode: string;
}

export interface AuditReport {
  schema: string;
  generatedAt: string;
  generatedBy: { email: string; role: Role };
  collection: string;
  liveVersion: number;
  chain: { valid: boolean; entries: number; headHash: string; algorithm: string };
  policySetHash: string;
  activePolicies: { id: string; docName: string; section: string; minRole: Role; sha256: string; approvedAt: string; approvedBy: string; contentHash: string }[];
  omittedPolicies?: number; // clauses above the exporter's role: counted, not listed
  auditLogs: AuditLog[];
  deniedQuestions?: AuditLog[]; // L3 only
  tickets: Ticket[];
  reportHash: string;
}

export type ApiOk<T> = { ok: true } & T;
export interface ApiErr {
  ok: false;
  code: string;
  error: string;
}
export type ApiResult<T> = ApiOk<T> | ApiErr;

/* ───────────────────────── Client helpers ───────────────────────── */

// ISO 27001 (A 5.1) and NIS-2 ask for reviews "at planned intervals"; one year is the usual one.
// shortcut: one interval for every document, a setting per document once a customer needs it
export const REVIEW_MONTHS = 12;
export function reviewDue(last: string | undefined, now = new Date()): boolean {
  if (!last) return false;
  const due = new Date(last);
  due.setMonth(due.getMonth() + REVIEW_MONTHS);
  return due <= now;
}

export const citationLabel = (c: Pick<LiveChunk, "docName" | "section">) => `${c.docName} ${c.section.split(" ")[0]}`;

export const formatTime = (iso: string) =>
  new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" });

// Enterprise webhook body that the Jira / ServiceNow connector would send for a ticket (shown in demo mode only: there is no such connector yet).
export function buildTicketPayload(t: Ticket): Record<string, unknown> {
  const sla = t.slaDue ?? new Date(new Date(t.createdAt).getTime() + (t.type === "POLICY_SYNC" ? 5 : 2) * 86_400_000).toISOString();
  return {
    endpoint: t.system === "ServiceNow" ? "POST /api/now/table/incident" : "POST /rest/api/3/issue",
    system: t.system === "ServiceNow" ? "ServiceNow" : "Jira",
    projectKey: "SEC",
    issueType: t.type === "POLICY_SYNC" ? "Policy-Conflict" : "Knowledge-Gap",
    summary: t.title,
    description: t.description,
    queue: t.queue,
    reporter: t.createdBy,
    sha256: t.sha256 ?? null,
    conflictingDoc: t.targetDoc,
    stagingRef: t.ref,
    priority: t.type === "POLICY_SYNC" ? "High" : "Medium",
    slaDue: sla,
    status: t.status,
  };
}

export const shortHash = (h: string) => `${h.slice(0, 8)}…${h.slice(-6)}`;

export const QUICK_ACTIONS: { input: string; domain: string; minRole: Role; fallback?: boolean }[] = [
  { input: "Darf ich das auch im Zug machen?", domain: "Mobile Work", minRole: "L1" },
  { input: "Wie lang muss mein Passwort sein?", domain: "Passwort-Policy", minRole: "L1" },
  { input: "Bis wann muss ein Sicherheitsvorfall nach NIS-2 gemeldet werden?", domain: "NIS-2 Meldepflicht", minRole: "L2" },
  {
    input: "Darf ich private KI-Tools wie ChatGPT für Kundenangebote nutzen?",
    domain: "Out-of-Scope · Fallback",
    minRole: "L1",
    fallback: true,
  },
];

const authHeader = (token: string | null): Record<string, string> => (token ? { Authorization: `Bearer ${token}` } : {});

export async function callApi<T extends object>(
  action: string,
  payload: Record<string, unknown> = {},
  token: string | null = null
): Promise<ApiResult<T>> {
  try {
    const res = await fetch("/api/v1", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeader(token) },
      body: JSON.stringify({ action, ...payload }),
      cache: "no-store",
    });
    return (await res.json()) as ApiResult<T>;
  } catch {
    return { ok: false, code: "NETWORK", error: "Backend nicht erreichbar." };
  }
}

// Multipart variant for file uploads (Pipeline A). The browser sets the boundary, so no Content-Type header here.
export async function callApiForm<T extends object>(action: string, fields: FormData, token: string | null = null): Promise<ApiResult<T>> {
  try {
    fields.set("action", action);
    const res = await fetch("/api/v1", { method: "POST", headers: authHeader(token), body: fields, cache: "no-store" });
    return (await res.json()) as ApiResult<T>;
  } catch {
    return { ok: false, code: "NETWORK", error: "Backend nicht erreichbar." };
  }
}

export async function fetchSnapshot(token: string | null): Promise<ApiResult<Snapshot>> {
  try {
    const res = await fetch("/api/v1", { headers: authHeader(token), cache: "no-store" });
    const body = await res.json();
    return res.ok ? { ...(body as Snapshot), ok: true } : (body as ApiErr); // e.g. DB_MISSING says what to do
  } catch {
    return { ok: false, code: "NETWORK", error: "Backend nicht erreichbar." };
  }
}
