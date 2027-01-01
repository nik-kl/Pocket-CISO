"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ChevronRight, Printer, Search, ShieldAlert, ShieldCheck, X } from "lucide-react";
import { L1_SESSION, ROLE_META, ROLE_RANK, REVIEW_MONTHS, callApi, formatTime, reviewDue, shortHash, type AuditLog, type AuditReport, type LiveChunk, type OldVersion, type Role, type Session, type Snapshot, type Ticket } from "@/lib/mock-store";
import { BackButton, Badge, Button, Folder, LinkButton, Modal, Note, READERS, Tabs, inputCls, sectionLabel, type BadgeTone } from "./ui-primitives";
import { AnswerEditor, AnswerList, answerTo, type Draft } from "./ApprovedAnswers";
import { readableChunk } from "@/lib/plain-text";

type Tab = "docs" | "answers" | "tasks" | "log";
/** What "Bestand" shows. The page holds it, so other views can link to a document or to the tasks. */
export interface Place {
  tab: Tab;
  doc: string | null; // opened document, only in "docs"
}

interface Props {
  session: Session;
  snap: Snapshot | null;
  refresh: () => Promise<void>;
  notify: (text: string, tone?: "ok" | "bad" | "info") => void;
  place: Place;
  onPlace: (to: Place) => void;
}

const STATUS_TONE: Record<AuditLog["status"], BadgeTone> = { SUCCESS: "ok", FAILED: "bad", DENIED: "warn", INFO: "neutral" };
const STATUS_TEXT: Record<AuditLog["status"], string> = { SUCCESS: "Erledigt", FAILED: "Fehlgeschlagen", DENIED: "Verweigert", INFO: "Hinweis" };
// what the codes of the audit log mean; exports keep the codes, an unknown code is shown as it is
const ACTION_TEXT: Record<string, string> = {
  ACCESS_DENIED: "Zugriff verweigert", ACCOUNT_ACCEPT: "Kontenliste bestätigt", ACCOUNT_ADD: "Konto angelegt", ACCOUNT_LOCK: "Konto gesperrt", ACCOUNT_RESET: "Neues Startpasswort",
  ACCOUNT_ROLE: "Rolle geändert", ACCOUNT_UNLOCK: "Konto entsperrt", ANSWER_APPROVED: "Antwort freigegeben", ANSWER_ENDED: "Antwort beendet", APPROVED_AND_MERGED: "Dokument freigegeben", AUDIT_EXPORT: "Audit-Bericht erstellt", AUTH_ELEVATION_FAILED: "Anmeldung fehlgeschlagen",
  AUTH_ELEVATION_SUCCESS: "Angemeldet", AUTH_LOGOUT: "Abgemeldet", AUTO_CONNECTOR_SYNC: "Datei aus Eingangsordner gelesen", DB_INITIALIZED: "Datenbank angelegt", DEMO_RESET: "Demo zurückgesetzt",
  DOCUMENT_REVIEWED: "Dokument geprüft", DOCUMENT_WITHDRAWN: "Dokument zurückgezogen", INBOX_FAILED: "Datei nicht lesbar", LIVE_BASELINE: "Bestand festgehalten", MERGE_BLOCKED: "Freigabe angehalten", PASSWORD_CHANGED: "Passwort geändert",
  POLICY_STAGED: "Dokument eingereicht", RBAC_DENIED: "Rolle reicht nicht", REJECTED: "Entwurf abgelehnt", REPLACEMENT_DECIDED: "Über Ersetzen entschieden", STAGING_REFRESHED: "Veralteter Entwurf verworfen",
  SYNC_TICKET_CREATED: "Aufgabe zu Widerspruch", TICKET_CREATED: "Frage weitergegeben", TICKET_RESOLVED: "Aufgabe erledigt", UPLOAD_REJECTED: "Datei abgewiesen",
};

// Neutralise spreadsheet formula injection: cells starting with = + - @ are prefixed with an apostrophe.
const csvCell = (v: unknown) => {
  let t = String(v ?? "");
  if (/^[=+\-@\t\r]/.test(t)) t = `'${t}`;
  return `"${t.replace(/"/g, '""')}"`;
};
const csvRow = (cells: unknown[]) => cells.map(csvCell).join(",");

function reportToCsv(r: AuditReport): string {
  return [
    csvRow(["# POCKET CISO — NIS-2 AUDIT REPORT"]),
    csvRow(["schema", r.schema]), csvRow(["generatedAt", r.generatedAt]), csvRow(["generatedBy", `${r.generatedBy.email} (${r.generatedBy.role})`]),
    csvRow(["collection", r.collection]), csvRow(["liveVersion", r.liveVersion]), csvRow(["chainValid", r.chain.valid]), csvRow(["chainEntries", r.chain.entries]),
    csvRow(["chainHeadHash", r.chain.headHash]), csvRow(["chainAlgorithm", r.chain.algorithm]), csvRow(["policySetHash", r.policySetHash]), csvRow(["reportHash", r.reportHash]),
    "",
    csvRow(["# ACTIVE POLICIES"]),
    csvRow(["id", "docName", "section", "minRole", "contentHash(sha256 recomputed)", "approvedAt", "approvedBy"]),
    ...r.activePolicies.map((p) => csvRow([p.id, p.docName, p.section, p.minRole, p.contentHash, p.approvedAt, p.approvedBy])),
    ...(r.omittedPolicies ? [csvRow(["# NICHT ENTHALTEN (Leserolle zu niedrig)", r.omittedPolicies])] : []),
    "",
    csvRow(["# AUDIT LOG"]),
    csvRow(["id", "timestamp", "actor", "role", "action", "target", "status", "detail", "prevHash", "hash", "hashVersion"]),
    ...[...r.auditLogs, ...(r.deniedQuestions ?? [])].map((a) => csvRow([a.id, a.timestamp, a.actor, a.role, a.action, a.target, a.status, a.detail, a.prevHash, a.hash, a.v ?? "legacy"])),
    "",
    csvRow(["# TICKETS"]),
    csvRow(["id", "type", "system", "status", "createdBy", "createdAt", "title", "targetDoc", "sha256", "slaDue", "resolvedBy", "resolutionNote"]),
    ...r.tickets.map((t) => csvRow([t.id, t.type, t.system, t.status, t.createdBy, t.createdAt, t.title, t.targetDoc, t.sha256, t.slaDue, t.resolvedBy, t.resolutionNote])),
  ].join("\r\n");
}

function download(filename: string, content: string, mime: string) {
  const url = URL.createObjectURL(new Blob([content], { type: `${mime};charset=utf-8` }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const bySection = (x: { section: string }, y: { section: string }) => x.section.localeCompare(y.section, "de", { numeric: true });

const person = (actor: string) => (actor === L1_SESSION.email ? "Ohne Anmeldung" : actor); // L1 has no login: its address is a placeholder

const day = (iso: string) => formatTime(iso).split(",")[0];

const rolesOf = (sections: LiveChunk[]) => [...new Set(sections.map((c) => c.minRole))].sort();
const readers = (roles: Role[]) => roles.map((r, i) => (i ? `teils ${r === "L3" ? "nur CISO" : READERS[r]}` : READERS[r])).join(", ");

const nextReview = (last: string) => {
  const d = new Date(last);
  d.setMonth(d.getMonth() + REVIEW_MONTHS);
  return day(d.toISOString());
};

const LOG_PAGE = 30;

// View 3: the documents in force (RBAC-filtered), approved answers, tasks and the hash-chained audit log.
export default function KnowledgeAndAuditView({ session, snap, refresh, notify, place, onPlace }: Props) {
  const [withdraw, setWithdraw] = useState<string | null>(null); // document to withdraw
  const [reason, setReason] = useState("");
  const [query, setQuery] = useState("");
  const [reader, setReader] = useState<Role | "">("");
  const [resetOpen, setResetOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState<"json" | "csv" | "print" | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [resolving, setResolving] = useState<string | null>(null);
  const [attestation, setAttestation] = useState<AuditReport | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [logLimit, setLogLimit] = useState(LOG_PAGE);

  const isCiso = session.role === "L3";
  const privileged = ROLE_RANK[session.role] >= ROLE_RANK.L2;
  const tab: Tab = (place.tab === "answers" && !isCiso) || !privileged ? "docs" : place.tab; // after a role change
  // Questions arrive from other people, also while this view is open.
  useEffect(() => {
    if (!privileged) return;
    void refresh();
    const t = setInterval(() => void refresh(), 15_000);
    return () => clearInterval(t);
  }, [privileged, refresh]);

  const documents = useMemo(() => {
    const byName = new Map<string, LiveChunk[]>();
    for (const c of snap?.chunks ?? []) byName.set(c.docName, [...(byName.get(c.docName) ?? []), c]);
    return [...byName].map(([name, sections]) => ({ name, sections: sections.sort(bySection), roles: rolesOf(sections) })).sort((a, b) => a.name.localeCompare(b.name, "de"));
  }, [snap?.chunks]);
  const words = query.trim().toLowerCase();
  const hit = (c: LiveChunk) => [c.section, c.content, c.sha256].some((f) => f.toLowerCase().includes(words));
  const found = documents.filter((d) => (!reader || d.roles.includes(reader)) && (!words || d.name.toLowerCase().includes(words) || d.sections.some(hit)));
  const isDue = (name: string) => reviewDue(snap?.lastReviews?.[name]);
  const opened = tab === "docs" ? documents.find((d) => d.name === place.doc) : undefined;

  const audit = useMemo(() => [...(snap?.audit ?? [])].reverse(), [snap?.audit]);
  const tickets = useMemo(() => [...(snap?.tickets ?? [])].reverse(), [snap?.tickets]);
  const openTickets = tickets.filter((t) => t.status !== "resolved");
  const solved = tickets.filter((t) => t.status === "resolved");
  const staleAnswers = snap?.approvedAnswers?.filter((a) => a.state === "stale").length;

  const reset = async () => {
    setBusy(true);
    const r = await callApi("reset_demo", {}, session.token);
    setBusy(false);
    setResetOpen(false);
    if (r.ok) notify("Demo-Datenbank zurückgesetzt.", "ok");
    else notify(r.error, "bad");
    await refresh();
  };

  const confirmReview = async (name: string) => {
    setBusy(true);
    const r = await callApi<{ docName: string }>("review", { docName: name }, session.token);
    setBusy(false);
    if (r.ok) notify(`${name} gilt weiter. Nächste Prüfung in ${REVIEW_MONTHS} Monaten.`, "ok");
    else notify(r.error, "bad");
    await refresh();
  };

  const doWithdraw = async () => {
    setBusy(true);
    const r = await callApi<{ docName: string; withdrawn: number }>("withdraw", { docName: withdraw, reason }, session.token);
    setBusy(false);
    if (!r.ok) return notify(r.error, "bad"); // the reason stays in the dialog
    setWithdraw(null);
    onPlace({ tab: "docs", doc: null });
    notify(`${r.docName} ist nicht mehr in Kraft (${r.withdrawn} Abschnitt${r.withdrawn === 1 ? "" : "e"}).`, "ok");
    await refresh();
  };

  const resolveTicket = async (t: Ticket) => {
    setResolving(t.id);
    const r = await callApi<{ ticket: Ticket; conflictsUpdated: number }>("resolve_ticket", { ticketId: t.id, resolutionNote: notes[t.id] ?? "", reply: replies[t.id] ?? "" }, session.token);
    setResolving(null);
    if (r.ok) notify(`${t.id} erledigt${r.conflictsUpdated ? `, ${r.conflictsUpdated === 1 ? "1 Widerspruch gilt" : `${r.conflictsUpdated} Widersprüche gelten`} als geklärt` : ""}.`, "ok");
    else notify(r.error, "bad");
    await refresh();
  };

  const exportReport = async (fmt: "json" | "csv" | "print") => {
    setExporting(fmt);
    const r = await callApi<{ report: AuditReport }>("export_report", {}, session.token);
    setExporting(null);
    if (!r.ok) return notify(r.error, "bad");
    if (fmt === "print") {
      setAttestation(r.report);
      await refresh();
      return;
    }
    const stamp = r.report.generatedAt.replace(/[:.]/g, "-");
    if (fmt === "json") download(`pocket-ciso-nis2-audit-${stamp}.json`, JSON.stringify(r.report, null, 2), "application/json");
    else download(`pocket-ciso-nis2-audit-${stamp}.csv`, `\uFEFF${reportToCsv(r.report)}`, "text/csv");
    notify(`Audit-Bericht heruntergeladen (SHA-256 ${r.report.reportHash.slice(0, 12)}…).`, "ok");
    await refresh();
  };

  const ticket = (t: Ticket) => (
    <TicketCard
      key={t.id}
      ticket={t}
      note={notes[t.id] ?? ""}
      onNote={(v) => setNotes((n) => ({ ...n, [t.id]: v }))}
      reply={replies[t.id] ?? ""}
      onReply={(v) => setReplies((n) => ({ ...n, [t.id]: v }))}
      busy={resolving === t.id}
      onResolve={() => void resolveTicket(t)}
      onAnswer={isCiso && t.type === "KNOWLEDGE_GAP" ? () => setDraft({ ticket: t, old: answerTo(t, snap?.approvedAnswers) }) : undefined}
    />
  );

  const rows = (title: string, list: typeof documents) => list.length > 0 && (
    <section className="mt-5">
      <h2 className="mb-2 text-lg font-semibold">{title} <span className="font-normal text-muted">{list.length}</span></h2>
      <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-canvas">
        {list.map((d) => {
          const inside = words && !d.name.toLowerCase().includes(words) ? d.sections.filter(hit).length : 0;
          return (
            <li key={d.name}>
              <button onClick={() => onPlace({ tab: "docs", doc: d.name })} className={`grid min-h-14 w-full grid-cols-[minmax(0,1fr)_24px] items-center gap-x-5 px-4 py-2.5 text-left -outline-offset-4 hover:bg-raised ${COLS}`}>
                <span className="[overflow-wrap:anywhere]">
                  <span className="font-semibold">{d.name}</span>
                  {inside > 0 && <span className="block text-[15px] text-muted">{inside === 1 ? "1 Abschnitt passt" : `${inside} Abschnitte passen`}</span>}
                </span>
                <span className="col-start-1 text-base text-muted md:col-start-auto"><span className="md:sr-only">Lesen: </span>{readers(d.roles)}</span>
                <span className={`col-start-1 text-base md:col-start-auto ${isDue(d.name) ? "font-semibold text-bad" : "text-muted"}`}>
                  <span className="md:sr-only">{privileged ? "Nächste Prüfung: " : "In Kraft seit: "}</span>
                  {!privileged ? day(since(d.sections)) : isDue(d.name) ? "Jetzt fällig" : snap?.lastReviews?.[d.name] ? nextReview(snap.lastReviews[d.name]) : ""}
                </span>
                <ChevronRight size={20} className="col-start-2 row-span-3 row-start-1 text-muted md:col-start-auto md:row-span-1 md:row-start-auto" aria-hidden />
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );

  const hidden = (snap?.totalChunks ?? 0) - (snap?.chunks.length ?? 0);
  const at = opened ? documents.indexOf(opened) : -1;
  return (
    <div>
      {opened ? (
        <div className="max-w-4xl">
          <BackButton onClick={() => onPlace({ tab: "docs", doc: null })}>Alle Dokumente</BackButton>
          <Folder testId="document" name={opened.name} onOpen={(name) => onPlace({ tab: "docs", doc: name })}
            behind={(at > 1 ? [documents[at - 2], documents[at - 1]] : documents.filter((d) => d !== opened).slice(0, 2)).map((d) => d.name)}>
            <dl className="grid gap-x-8 gap-y-3.5 md:grid-cols-2">
              <Fact label="Wer darf lesen">{readers(opened.roles)}</Fact>
              <Fact label="In Kraft seit">{day(since(opened.sections))}</Fact>
              <Fact label="Freigegeben von">{[...new Set(opened.sections.map((c) => c.approvedBy ?? "CISO-Office"))].join(", ")}</Fact>
              {snap?.lastReviews?.[opened.name] && <Fact label="Nächste Prüfung" bad={isDue(opened.name)}>{isDue(opened.name) ? "Jetzt fällig" : nextReview(snap.lastReviews[opened.name])}</Fact>}
            </dl>
            {isDue(opened.name) && (
              <div className="mt-6 flex flex-col gap-4 rounded-lg bg-bad-soft px-5 py-4 md:flex-row md:items-center md:justify-between">
                <p>Dieses Dokument wurde seit {REVIEW_MONTHS} Monaten nicht geprüft. Stimmt der Inhalt noch?</p>
                {isCiso && <Button className="shrink-0" disabled={busy} onClick={() => void confirmReview(opened.name)}>Geprüft, gilt weiter</Button>}
              </div>
            )}
            <h3 className="mb-2.5 mt-7 text-xl font-semibold tracking-tight">Inhalt</h3>
            <div className="border-t border-line">
              {opened.sections.map((c) => (
                <details key={`${c.id}${words}`} open={(!!words && !opened.name.toLowerCase().includes(words) && hit(c)) || opened.sections.length === 1} className="border-b border-line">
                  <summary className="min-h-12 py-2.5 font-semibold [overflow-wrap:anywhere]">{sectionLabel(c.section)}{opened.roles.length > 1 && <span className="font-normal text-muted"> (Lesen: {READERS[c.minRole]})</span>}</summary>
                  <p className="whitespace-pre-line pb-4 font-serif text-lg leading-relaxed [overflow-wrap:anywhere]">{readableChunk(c.content)}</p>
                  {privileged && <p className="pb-4 text-[15px] text-muted [overflow-wrap:anywhere]">Freigegeben am {formatTime(c.updatedAt)}. Prüfsumme (SHA-256): {c.sha256}</p>}
                </details>
              ))}
            </div>
            {isCiso && (
              <>
                <OldVersions key={`${opened.name}${snap?.liveVersion}`} token={session.token} of={opened.name} />
                <div className="mt-6 flex flex-wrap justify-between gap-x-6 border-t border-line pt-2">
                  {!isDue(opened.name) && <LinkButton disabled={busy} onClick={() => void confirmReview(opened.name)}>Geprüft, gilt weiter</LinkButton>}
                  <LinkButton className="!text-bad" onClick={() => { setReason(""); setWithdraw(opened.name); }}>Dokument zurückziehen</LinkButton>
                </div>
              </>
            )}
          </Folder>
        </div>
      ) : (
        <>
          <h1 className="text-[28px] font-semibold leading-tight tracking-tight md:text-[34px]">Bestand</h1>
          {privileged ? (
            <div className="mb-6 mt-4">
              <Tabs label="Bestand" value={tab} onChange={(t) => onPlace({ tab: t, doc: null })} options={[
                ["docs", "Dokumente"],
                ...(isCiso ? [["answers", "Antworten", staleAnswers] as const] : []),
                ["tasks", "Aufgaben", openTickets.length],
                ["log", "Protokoll"],
              ]} />
            </div>
          ) : <p className="mb-6 mt-2 text-muted">Diese Dokumente sind in Kraft. Aus ihnen kommen die Antworten.</p>}

          {tab === "docs" && (
            <>
              <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between md:gap-6">
                <div className="relative md:w-[34rem]">
                  <Search size={20} className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" aria-hidden />
                  <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Name oder Inhalt suchen" aria-label="Dokumente durchsuchen" className={`${inputCls} !pl-11`} />
                </div>
                {privileged && (
                  <label className="flex items-center gap-2.5">
                    <span className="shrink-0 text-muted">Wer darf lesen?</span>
                    <select value={reader} onChange={(e) => setReader(e.target.value as Role | "")} className={inputCls}>
                      <option value="">Egal</option>
                      {(["L1", "L2", "L3"] as const).filter((r) => ROLE_RANK[r] <= ROLE_RANK[session.role]).map((r) => <option key={r} value={r}>{READERS[r]}</option>)}
                    </select>
                  </label>
                )}
              </div>
              {found.length > 0 ? (
                <p aria-hidden className={`mt-6 hidden gap-x-5 px-4 text-[15px] text-muted md:grid ${COLS}`}><span>Dokument</span><span>Wer darf lesen</span><span>{privileged ? "Nächste Prüfung" : "In Kraft seit"}</span></p>
              ) : <p className="mt-8 text-muted">{!snap ? "Wird geladen …" : documents.length ? "Kein Dokument passt zu dieser Suche." : "Noch kein Dokument in Kraft."}</p>}
              {rows("Bitte prüfen", found.filter((d) => isDue(d.name)))}
              {rows("In Kraft", found.filter((d) => !isDue(d.name)))}
              {hidden > 0 && <p className="mt-4 text-base text-muted">{hidden === 1 ? "1 weiterer Abschnitt ist" : `${hidden} weitere Abschnitte sind`} für Sie nicht freigegeben.</p>}
              {isCiso && (
                <details className="mt-8 border-y border-line">
                  <summary className="min-h-12 py-2.5 font-semibold">Ersetzte und zurückgezogene Dokumente</summary>
                  <OldVersions key={snap?.liveVersion} token={session.token} />
                </details>
              )}
              {isCiso && snap?.demo && <LinkButton className="mt-6" onClick={() => setResetOpen(true)}>Demo-Daten zurücksetzen</LinkButton>}
            </>
          )}

          {tab === "answers" && <AnswerList session={session} snap={snap} refresh={refresh} notify={notify} onEdit={setDraft} />}

          {tab === "tasks" && (
            <div className="max-w-4xl">
              <p className="text-muted">Widersprüche und offene Fragen, die jemand klären muss.</p>
              {!openTickets.length && <p className="mt-6">Nichts offen.</p>}
              <ul className="mt-5 grid gap-3">{openTickets.map(ticket)}</ul>
              {solved.length > 0 && (
                <details className="mt-8 border-y border-line">
                  <summary className="min-h-12 py-2.5 font-semibold">Erledigt <span className="font-normal text-muted">{solved.length}</span></summary>
                  <ul className="grid gap-3 pb-5 pt-1">{solved.map(ticket)}</ul>
                </details>
              )}
            </div>
          )}

          {tab === "log" && (
            <div className="max-w-4xl">
              <p className="text-muted">Jede Entscheidung mit Zeitpunkt und Person, neueste zuerst.</p>
              {snap?.integrity && (
                <Note tone={snap.integrity.valid ? "ok" : "bad"} className="mt-4">
                  {snap.integrity.valid ? `Unverändert: Alle ${snap.integrity.entries} Einträge passen zusammen (Hash-Kette geprüft).` : `Achtung: Das Protokoll wurde verändert, zuerst bei Eintrag ${snap.integrity.brokenAt}.`}
                </Note>
              )}
              <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-1">
                <Button variant="outline" onClick={() => void exportReport("print")} disabled={exporting !== null}>Audit-Bericht drucken oder als PDF</Button>
                {(["csv", "json"] as const).map((fmt) => (
                  <LinkButton key={fmt} onClick={() => void exportReport(fmt)} disabled={exporting !== null} aria-label={`Audit-Bericht herunterladen (${fmt.toUpperCase()})`}>{fmt === "csv" ? "Für Excel (CSV)" : "Rohdaten (JSON)"}</LinkButton>
                ))}
              </div>
              <ul className="mt-6 divide-y divide-line rounded-lg border border-line bg-canvas">
                {audit.slice(0, logLimit).map((a) => (
                  <li key={a.id} className="px-5 py-3.5 [overflow-wrap:anywhere]">
                    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
                      <strong className="font-semibold" title={a.action}>{ACTION_TEXT[a.action] ?? a.action}</strong>
                      {a.status !== "SUCCESS" && <Badge tone={STATUS_TONE[a.status]}>{STATUS_TEXT[a.status]}</Badge>}
                    </div>
                    <p>{a.target}</p>
                    <p className="text-base text-muted">{formatTime(a.timestamp)}, {person(a.actor)}{a.role !== "SYSTEM" && a.role !== "L1" && ` (${ROLE_META[a.role].label})`}</p>
                    {(a.detail || a.hash) && (
                      <details>
                        <summary className="min-h-11 py-2 text-base font-semibold text-brand">Einzelheiten</summary>
                        <p className="pb-2 text-base text-muted">{a.detail}</p>
                        {a.hash && <p className="pb-2 text-[15px] text-muted">Eintrag {a.id}<br />Prüfsumme: {a.hash}<br />Vorheriger Eintrag: {a.prevHash}</p>}
                      </details>
                    )}
                  </li>
                ))}
              </ul>
              {audit.length > logLimit ? <Button variant="outline" className="mt-4" onClick={() => setLogLimit((n) => n + LOG_PAGE)}>Ältere anzeigen</Button>
                : (snap?.auditTotal ?? 0) > audit.length && <p className="mt-4 text-base text-muted">Hier stehen die letzten {audit.length} von {snap!.auditTotal} Einträgen. Alle stehen im Audit-Bericht.</p>}
            </div>
          )}
        </>
      )}

      {draft && isCiso && <AnswerEditor draft={draft} session={session} snap={snap} refresh={refresh} notify={notify} onClose={() => setDraft(null)} />}
      {attestation && <AttestationSheet report={attestation} onClose={() => setAttestation(null)} />}

      <Modal
        open={withdraw !== null && isCiso}
        title="Dokument zurückziehen"
        onClose={() => setWithdraw(null)}
        footer={
          <>
            <Button variant="outline" onClick={() => setWithdraw(null)}>Abbrechen</Button>
            <Button variant="danger" onClick={doWithdraw} disabled={busy || reason.trim().length < 10}>
              Zurückziehen
            </Button>
          </>
        }
      >
        <p>
          <strong className="font-semibold [overflow-wrap:anywhere]">{withdraw}</strong> gilt danach nicht mehr und kommt in keiner Antwort mehr vor, mit allen Abschnitten.
          Der CISO kann den Text weiter unter „Ersetzte und zurückgezogene Dokumente“ lesen. Wieder in Kraft setzen heißt: neu einreichen und freigeben.
        </p>
        <label className="block font-semibold" htmlFor="withdraw-reason">Begründung, mindestens 10 Zeichen</label>
        <textarea id="withdraw-reason" autoFocus value={reason} onChange={(e) => setReason(e.target.value)} rows={3} maxLength={500} className={inputCls} placeholder="z. B. Ersetzt durch die Konzernrichtlinie vom 1. Januar." />
        <p className="text-base text-muted">Steht danach im Protokoll. IT und CISO können sie lesen.</p>
      </Modal>

      <Modal
        open={resetOpen}
        title="Demo-Daten zurücksetzen"
        onClose={() => setResetOpen(false)}
        footer={
          <>
            <Button variant="outline" onClick={() => setResetOpen(false)}>Abbrechen</Button>
            <Button variant="danger" onClick={reset} disabled={busy}>Zurücksetzen</Button>
          </>
        }
      >
        <p>Dokumente, Freigaben und Aufgaben sind danach wieder wie am Anfang, und das Protokoll beginnt neu. Das geht nur im Demo-Modus.</p>
      </Modal>
    </div>
  );
}

const COLS = "md:grid-cols-[minmax(0,1fr)_190px_150px_24px]";
const since = (sections: LiveChunk[]) => sections.reduce((at, c) => (c.updatedAt > at ? c.updatedAt : at), "");

function Fact({ label, bad, children }: { label: string; bad?: boolean; children: ReactNode }) {
  return (
    <div>
      <dt className="text-[15px] text-muted">{label}</dt>
      <dd className={`font-semibold [overflow-wrap:anywhere] ${bad ? "text-bad" : ""}`}>{children}</dd>
    </div>
  );
}

/** Versions that are no longer in force (L3), all or those that led to one document. The text is fetched when one is opened and dropped with this list. */
function OldVersions({ token, of }: { token: string | null; of?: string }) {
  const [versions, setVersions] = useState<OldVersion[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [texts, setTexts] = useState<Record<string, OldVersion>>({});

  useEffect(() => {
    let current = true;
    void callApi<{ versions: OldVersion[] }>("history", {}, token).then((r) => {
      if (!current) return;
      if (r.ok) setVersions(r.versions);
      else setError(r.error);
    });
    return () => { current = false; };
  }, [token]);

  const load = async (v: OldVersion) => {
    if (texts[v.id] || !v.intact) return;
    setError(null);
    const r = await callApi<{ versions: OldVersion[] }>("history", { id: v.id }, token);
    if (r.ok) setTexts((t) => ({ ...t, [v.id]: r.versions[0] }));
    else setError(r.error);
  };

  const names = new Set([of]); // newest first: each version found names the one before it
  const list = versions?.filter((v) => !of || ((names.has(v.docName) || names.has(v.replacedBy ?? "")) && !!names.add(v.docName)));
  if (of && !list?.length && !error) return null;
  return (
    <div className={of ? "" : "pb-4"} data-testid="old-versions">
      {of && <h3 className="mb-2.5 mt-7 text-xl font-semibold tracking-tight">Frühere Fassungen</h3>}
      {error && <Note tone="bad" role="alert">{error}</Note>}
      {!list?.length && !error && <p className="text-muted">{versions ? "Noch keine. Sie entstehen, sobald ein Dokument ersetzt oder zurückgezogen wird." : "Wird geladen …"}</p>}
      {list?.map((v) => (
        <details key={v.id} className="border-t border-line" onToggle={(e) => e.currentTarget.open && void load(v)}>
          <summary className="min-h-12 py-2.5 [overflow-wrap:anywhere]">
            <span className="font-semibold">{v.docName}</span>
            <span className="text-base text-muted">, {v.cause === "withdrawn" ? "zurückgezogen" : v.replacedBy && v.replacedBy !== v.docName && !of ? `ersetzt durch ${v.replacedBy}` : "ersetzt"} am {day(v.endedAt)} von {v.endedBy}</span>
          </summary>
          <div className="pb-5">
            {!v.intact ? (
              <Note tone="bad">Die Datei fehlt oder passt nicht mehr zum Protokoll (Eintrag {v.auditId}). Ihr Text wird deshalb nicht gezeigt. Bitte aus einer Sicherung wiederherstellen.</Note>
            ) : !texts[v.id] ? (
              <p className="text-muted">{error ? "Nicht geladen." : "Wird geladen …"}</p>
            ) : !texts[v.id].intact ? (
              <Note tone="bad">Die Datei wurde inzwischen verändert. Ihr Text wird deshalb nicht gezeigt.</Note>
            ) : (
              <>
                <Badge tone="warn">Gilt nicht mehr</Badge>
                {[...(texts[v.id].chunks ?? [])].sort(bySection).map((c) => (
                  <div key={c.id} className="mt-4">
                    <h4 className="font-semibold">{sectionLabel(c.section)} <span className="font-normal text-muted">(Lesen: {READERS[c.minRole]})</span></h4>
                    <p className="whitespace-pre-line font-serif [overflow-wrap:anywhere]">{readableChunk(c.content)}</p>
                  </div>
                ))}
              </>
            )}
          </div>
        </details>
      ))}
    </div>
  );
}

function TicketCard({ ticket: t, note, onNote, reply, onReply, busy, onResolve, onAnswer }: { ticket: Ticket; note: string; onNote: (v: string) => void; reply: string; onReply: (v: string) => void; busy: boolean; onResolve: () => void; onAnswer?: () => void }) {
  const [open, setOpen] = useState(false);
  const resolved = t.status === "resolved";
  return (
    <li data-testid="ticket" className="rounded-lg border border-line bg-canvas px-5 py-4 [overflow-wrap:anywhere]">
      <h2 className="font-semibold">{t.title}</h2>
      <p className="text-base text-muted">{t.id}, {person(t.createdBy)}, {formatTime(t.createdAt)}</p>
      <p className="mt-1.5 text-base">{t.description}</p>
      {resolved ? (
        <div className="mt-2 text-base">
          <p className="font-semibold text-ok">Erledigt{t.resolvedAt ? ` am ${formatTime(t.resolvedAt)}` : ""} von {t.resolvedBy}</p>
          {t.resolutionNote && <p>{t.resolutionNote}</p>}
          {t.reply && <p>Rückmeldung: „{t.reply}“</p>}
        </div>
      ) : !open ? (
        <div className="mt-3 flex flex-wrap gap-2.5">
          {onAnswer && <Button onClick={onAnswer}>Frage beantworten</Button>}
          <Button variant="outline" onClick={() => setOpen(true)}>{onAnswer ? "Nur erledigen" : "Erledigen"}</Button>
        </div>
      ) : (
        <div className="mt-4 space-y-4">
          <div>
            <label htmlFor={`note-${t.id}`} className="mb-1.5 block font-semibold">{t.type === "POLICY_SYNC" ? "Was wurde angepasst?" : "Was wurde geklärt?"}</label>
            <textarea id={`note-${t.id}`} autoFocus value={note} onChange={(e) => onNote(e.target.value)} rows={2} maxLength={500} className={inputCls} />
            <p className="mt-1.5 text-base text-muted">Steht danach im Protokoll. IT und CISO können es lesen.</p>
          </div>
          {t.receipts && (
            <div>
              <label htmlFor={`reply-${t.id}`} className="mb-1.5 block font-semibold">Rückmeldung an die fragende Person (optional)</label>
              <textarea id={`reply-${t.id}`} value={reply} onChange={(e) => onReply(e.target.value)} rows={2} maxLength={500} className={inputCls} />
              <p className="mt-1.5 text-base text-muted">Ist ohne Anmeldung lesbar.</p>
            </div>
          )}
          <div className="flex flex-wrap gap-2.5">
            <Button disabled={busy || note.trim().length < 3} onClick={onResolve}>Als erledigt markieren</Button>
            <Button variant="outline" onClick={() => setOpen(false)}>Abbrechen</Button>
          </div>
        </div>
      )}
    </li>
  );
}

const PRINT_CSS = `
@page { size: A4; margin: 14mm; }
@media print {
  body > *:not(#nis2-print-root) { display: none !important; }
  html, body { background: #fff !important; height: auto !important; overflow: visible !important; }
  #nis2-print-root { position: static !important; overflow: visible !important; background: #fff !important; padding: 0 !important; }
  .nis2-keep { break-inside: avoid; }
}`;

const sheetTh = "border-b border-zinc-300 bg-zinc-100 px-2.5 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-zinc-600";
const sheetTd = "border-b border-zinc-200 px-2.5 py-1.5 align-top";

// Printable audit report. Rendered into <body> (portal) so window.print() outputs only this sheet.
function AttestationSheet({ report, onClose }: { report: AuditReport; onClose: () => void }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  const approvals = report.auditLogs.filter((a) => a.action === "APPROVED_AND_MERGED").slice(-5).reverse();
  const valid = report.chain.valid;

  return createPortal(
    <div id="nis2-print-root" role="dialog" aria-modal="true" aria-label="Audit-Bericht" className="fixed inset-0 z-[60] overflow-y-auto bg-black/60 p-4">
      <style>{PRINT_CSS}</style>
      <div className="mx-auto max-w-4xl overflow-hidden rounded-xl bg-white text-zinc-900 shadow-pop print:max-w-none print:rounded-none print:shadow-none">
        <div className="flex items-center justify-between gap-3 border-b border-zinc-200 bg-zinc-50 px-4 py-3 sm:px-6 print:hidden">
          <span className="text-sm font-semibold">Audit-Bericht · Vorschau</span>
          <div className="flex items-center gap-2">
            <Button onClick={() => window.print()}><Printer size={18} aria-hidden /> Drucken oder als PDF speichern</Button>
            <button onClick={onClose} aria-label="Schließen" className="flex h-11 w-11 items-center justify-center rounded-lg text-zinc-600 hover:bg-zinc-200 hover:text-zinc-900"><X size={20} aria-hidden /></button>
          </div>
        </div>

        <div className="space-y-6 px-4 py-8 text-[13px] sm:px-8 leading-6">
          <header className="flex flex-col items-start justify-between gap-6 border-b-2 sm:flex-row print:flex-row border-zinc-900 pb-4">
            <div>
              <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-zinc-500">Pocket CISO · Richtlinien im eigenen Haus</div>
              <h1 className="mt-1 text-2xl font-semibold tracking-tight">Audit-Bericht</h1>
              <p className="text-zinc-600">Nachweis über Richtlinienstand und Integrität des Audit Trails (NIS-2 Art. 21 · ISO/IEC 27001 A.5)</p>
            </div>
            <dl className="shrink-0 space-y-0.5 text-[11px] sm:text-right print:text-right text-zinc-600">
              <div>Erstellt: <span className="font-mono text-zinc-900">{formatTime(report.generatedAt)}</span></div>
              <div>Von: <span className="font-mono text-zinc-900">{report.generatedBy.email} ({report.generatedBy.role})</span></div>
              <div>Collection: <span className="font-mono text-zinc-900">{report.collection} · v{report.liveVersion}</span></div>
            </dl>
          </header>

          <section className="nis2-keep grid gap-3 sm:grid-cols-3">
            <div className={`rounded-lg border p-3 ${valid ? "border-emerald-300 bg-emerald-50" : "border-rose-300 bg-rose-50"}`}>
              <div className="text-[10px] font-semibold uppercase tracking-wide text-zinc-600">Integrität Audit-Kette</div>
              <div className={`mt-1 flex items-center gap-1.5 text-sm font-semibold ${valid ? "text-emerald-800" : "text-rose-800"}`}>
                {valid ? <ShieldCheck size={15} /> : <ShieldAlert size={15} />} {valid ? "VERIFIZIERT" : "MANIPULATION ERKANNT"}
              </div>
              <div className="mt-0.5 text-[11px] text-zinc-600">{report.chain.entries} Einträge neu berechnet</div>
            </div>
            <div className="rounded-lg border border-zinc-200 p-3">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-zinc-600">Gültige Abschnitte</div>
              <div className="mt-1 text-sm font-semibold">{report.activePolicies.length}</div>
              <div className="mt-0.5 text-[11px] text-zinc-600">{new Set(report.activePolicies.map((p) => p.docName)).size} Dokumente{report.omittedPolicies ? ` · ${report.omittedPolicies} weitere nur für L3` : ""}</div>
            </div>
            <div className="rounded-lg border border-zinc-200 p-3">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-zinc-600">Offene Aufgaben</div>
              <div className="mt-1 text-sm font-semibold">{report.tickets.filter((t) => t.status !== "resolved").length} von {report.tickets.length}</div>
              <div className="mt-0.5 text-[11px] text-zinc-600">Widersprüche und offene Fragen</div>
            </div>
          </section>

          <section className="nis2-keep space-y-1.5">
            <h2 className="text-[11px] font-semibold uppercase tracking-[0.12em] text-zinc-500">Kryptografische Kennzahlen</h2>
            <dl className="grid gap-x-4 gap-y-1 font-mono text-[10px] sm:grid-cols-[150px_1fr]">
              <dt className="text-zinc-500">policySetHash</dt><dd className="break-all">{report.policySetHash}</dd>
              <dt className="text-zinc-500">chain.headHash</dt><dd className="break-all">{report.chain.headHash}</dd>
              <dt className="text-zinc-500">reportHash</dt><dd className="break-all">{report.reportHash}</dd>
            </dl>
            <p className="text-[11px] text-zinc-500">policySetHash = SHA-256 über die kanonische JSON-Liste der aktiven Policies (Metadaten + aus dem Inhalt neu berechneter Hash); reportHash = SHA-256 über den gesamten Bericht (Policies, Audit-Log, Tickets, Kettenstatus). Kette: {report.chain.algorithm}</p>
          </section>

          <section className="space-y-1.5">
            <h2 className="text-[11px] font-semibold uppercase tracking-[0.12em] text-zinc-500">Aktive Richtlinien (SHA-256)</h2>
            <div className="overflow-x-auto print:overflow-visible"><table className="w-full border-separate border-spacing-0 overflow-hidden rounded-md border border-zinc-300 text-[11px]">
              <thead><tr><th className={sheetTh}>Dokument</th><th className={sheetTh}>Abschnitt</th><th className={sheetTh}>Min.</th><th className={sheetTh}>SHA-256</th></tr></thead>
              <tbody>
                {report.activePolicies.map((p) => (
                  <tr key={p.id} className="nis2-keep">
                    <td className={`${sheetTd} font-mono`}>{p.docName}</td>
                    <td className={sheetTd}>{p.section}</td>
                    <td className={`${sheetTd} font-mono`}>{p.minRole}</td>
                    <td className={`${sheetTd} break-all font-mono text-[9px] text-zinc-600`}>{p.contentHash}{p.contentHash !== p.sha256 ? " ⚠ abweichend vom gespeicherten Hash" : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          </section>

          <section className="nis2-keep space-y-1.5">
            <h2 className="text-[11px] font-semibold uppercase tracking-[0.12em] text-zinc-500">Letzte CISO-Freigaben</h2>
            <div className="overflow-x-auto print:overflow-visible"><table className="w-full border-separate border-spacing-0 overflow-hidden rounded-md border border-zinc-300 text-[11px]">
              <thead><tr><th className={sheetTh}>Zeitpunkt</th><th className={sheetTh}>Dokument</th><th className={sheetTh}>Freigegeben durch</th><th className={sheetTh}>Konfliktbehandlung</th><th className={sheetTh}>Audit-Hash</th></tr></thead>
              <tbody>
                {approvals.length === 0 && <tr><td colSpan={5} className="px-2.5 py-4 text-center text-zinc-500">Noch keine Freigaben im Audit Trail.</td></tr>}
                {approvals.map((a) => (
                  <tr key={a.id}>
                    <td className={`${sheetTd} whitespace-nowrap`}>{formatTime(a.timestamp)}</td>
                    <td className={`${sheetTd} font-mono`}>{a.target}</td>
                    <td className={sheetTd}>{a.actor} <span className="font-mono">({a.role})</span></td>
                    <td className={`${sheetTd} text-zinc-600`}>{a.detail}</td>
                    <td className={`${sheetTd} font-mono text-[9px] text-zinc-600`} title={a.hash}>{shortHash(a.hash)}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          </section>

          <footer className="nis2-keep grid gap-6 border-t border-zinc-300 pt-5 sm:grid-cols-2">
            {["Unterschrift CISO", "Datum / Ort"].map((label) => (
              <div key={label}>
                <div className="h-10 border-b border-zinc-400" />
                <div className="mt-1 text-[11px] text-zinc-500">{label}</div>
              </div>
            ))}
            <p className="text-[10px] leading-4 text-zinc-500 sm:col-span-2">
              Pocket CISO Assistenzsystem — Keine rechtsverbindliche Freigabe. Dieses Dokument wurde automatisiert aus der lokalen Policy-Datenbank erzeugt; die Hash-Werte können anhand des exportierten JSON-Audit-Reports unabhängig nachgerechnet werden.
            </p>
          </footer>
        </div>
      </div>
    </div>,
    document.body
  );
}
