"use client";

import { Fragment, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { CheckCircle2, ChevronDown, ChevronRight, Archive, CalendarClock, Database, FileDown, Loader2, Lock, MessageSquareText, Printer, RotateCcw, Search, ShieldCheck, ShieldAlert, Ticket as TicketIcon, Webhook, X } from "lucide-react";
import { L1_SESSION, ROLE_RANK, REVIEW_MONTHS, buildTicketPayload, callApi, formatTime, reviewDue, shortHash, type AuditLog, type AuditReport, type OldVersion, type Session, type Snapshot, type Ticket } from "@/lib/mock-store";
import { Badge, Button, Modal, inputCls, roleTone, type BadgeTone } from "./ui-primitives";
import { AnswerEditor, AnswerList, answerTo, type Draft } from "./ApprovedAnswers";
import { readableChunk } from "@/lib/plain-text";

interface Props {
  session: Session;
  snap: Snapshot | null;
  refresh: () => Promise<void>;
  notify: (text: string, tone?: "ok" | "bad" | "info") => void;
}

const STATUS_TONE: Record<AuditLog["status"], BadgeTone> = { SUCCESS: "ok", FAILED: "bad", DENIED: "warn", INFO: "neutral" };
const STATUS_TEXT: Record<AuditLog["status"], string> = { SUCCESS: "erledigt", FAILED: "fehlgeschlagen", DENIED: "verweigert", INFO: "Hinweis" };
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

const th = "sticky top-0 z-10 border-b border-line bg-surface px-4 py-2.5 text-left text-[10px] font-semibold uppercase tracking-[0.1em] text-faint";
const td = "border-b border-line px-4 py-2.5 align-top";

type Tab = "chunks" | "audit" | "answers" | "history";

// View 3: inspect the Live Vector DB (RBAC-filtered), the hash-chained audit trail and all tickets.
export default function KnowledgeAndAuditView({ session, snap, refresh, notify }: Props) {
  const [tab, setTab] = useState<Tab>("chunks");
  const [withdraw, setWithdraw] = useState<string | null>(null); // document to withdraw
  const [reason, setReason] = useState("");
  const [query, setQuery] = useState("");
  const [openDoc, setOpenDoc] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [resetOpen, setResetOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState<"json" | "csv" | "print" | null>(null);
  const [openTicket, setOpenTicket] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [resolving, setResolving] = useState<string | null>(null);
  const [attestation, setAttestation] = useState<AuditReport | null>(null);

  const [draft, setDraft] = useState<Draft | null>(null);

  const isCiso = session.role === "L3";
  const shown: Tab = (tab === "history" || tab === "answers") && !isCiso ? "chunks" : tab; // after a role change
  const privileged = ROLE_RANK[session.role] >= ROLE_RANK.L2;
  // Questions arrive from other people, also while this view is open.
  useEffect(() => {
    if (!privileged) return;
    void refresh();
    const t = setInterval(() => void refresh(), 15_000);
    return () => clearInterval(t);
  }, [privileged, refresh]);
  const documents = useMemo(() => {
    const q = query.trim().toLowerCase();
    const all = [...(snap?.chunks ?? [])].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
    const byName = new Map<string, typeof all>();
    for (const c of all) {
      if (q && ![c.docName, c.section, c.content, c.sha256, c.minRole].some((f) => f.toLowerCase().includes(q))) continue;
      byName.set(c.docName, [...(byName.get(c.docName) ?? []), c]);
    }
    return byName;
  }, [snap?.chunks, query]);
  const documentCount = useMemo(() => new Set(snap?.chunks.map((c) => c.docName)).size, [snap?.chunks]);
  const due = Object.values(snap?.lastReviews ?? {}).filter((at) => reviewDue(at)).length;
  const audit = useMemo(() => [...(snap?.audit ?? [])].reverse(), [snap?.audit]);
  const tickets = useMemo(() => [...(snap?.tickets ?? [])].reverse().sort((a, b) => Number(a.status === "resolved") - Number(b.status === "resolved")), [snap?.tickets]); // open ones first
  const openTickets = tickets.filter((t) => t.status !== "resolved").length;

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
    notify(`${r.docName} ist nicht mehr in Kraft (${r.withdrawn} Abschnitt${r.withdrawn === 1 ? "" : "e"}).`, "ok");
    await refresh();
  };

  const resolveTicket = async (t: Ticket) => {
    setResolving(t.id);
    const r = await callApi<{ ticket: Ticket; conflictsUpdated: number }>("resolve_ticket", { ticketId: t.id, resolutionNote: notes[t.id] ?? "", reply: replies[t.id] ?? "" }, session.token);
    setResolving(null);
    if (r.ok) notify(`${t.id} erledigt${r.conflictsUpdated ? ` — ${r.conflictsUpdated} Konflikt(e) als adressiert markiert` : ""}.`, "ok");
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

  const tabBtn = (id: Tab, label: string, count?: number) => (
    <button
      role="tab"
      aria-selected={shown === id}
      onClick={() => setTab(id)}
      className={`-mb-px flex items-center gap-2 border-b-2 px-1 pb-3 text-[13px] font-medium transition-colors ${shown === id ? "border-brand text-fg" : "border-transparent text-faint hover:text-fg"}`}
    >
      {label}
      {count !== undefined && <Badge>{count}</Badge>}
    </button>
  );

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <div className="shrink-0 space-y-4 px-4 pt-6 md:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-lg font-semibold tracking-tight text-fg">
              <Database size={18} className="text-brand-fg" /> Bestand &amp; Audit
            </h1>
            <p className="mt-0.5 text-xs text-faint">
              Stand {snap?.liveVersion ?? "…"} · Für {session.role} lesbar: {snap?.chunks.length ?? 0} von {snap?.totalChunks ?? 0} Abschnitten
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {privileged && (
              <div className="inline-flex items-center overflow-hidden rounded-lg border border-line-strong bg-canvas text-[13px] shadow-sm">
                <span className="flex items-center gap-1.5 px-3 py-2 font-medium text-fg">
                  <FileDown size={14} className="text-brand-fg" /> Audit-Bericht
                </span>
                {(["json", "csv"] as const).map((fmt) => (
                  <button
                    key={fmt}
                    onClick={() => void exportReport(fmt)}
                    disabled={exporting !== null}
                    aria-label={`Audit-Bericht herunterladen (${fmt.toUpperCase()})`}
                    className="flex items-center gap-1 border-l border-line px-3 py-2 font-mono text-xs font-semibold text-muted transition-colors hover:bg-raised hover:text-fg disabled:opacity-50"
                  >
                    {exporting === fmt && <Loader2 size={12} className="animate-spin" />} {fmt.toUpperCase()}
                  </button>
                ))}
                <button
                  onClick={() => void exportReport("print")}
                  disabled={exporting !== null}
                  aria-label="Audit-Bericht drucken oder als PDF speichern"
                  className="flex items-center gap-1.5 border-l border-line px-3 py-2 text-xs font-semibold text-muted transition-colors hover:bg-raised hover:text-fg disabled:opacity-50"
                >
                  {exporting === "print" ? <Loader2 size={12} className="animate-spin" /> : <Printer size={12} />} Drucken / PDF
                </button>
              </div>
            )}
            {isCiso && snap?.demo && (
              <Button variant="outline" onClick={() => setResetOpen(true)}>
                <RotateCcw size={13} /> Demo-Daten zurücksetzen
              </Button>
            )}
          </div>
        </div>
        <div role="tablist" className="flex flex-wrap gap-x-6 gap-y-3 whitespace-nowrap border-b border-line">
          {tabBtn("chunks", "Gültige Dokumente", documentCount)}
          {tabBtn("audit", "Aufgaben & Audit-Log", privileged ? openTickets : undefined)}
          {isCiso && tabBtn("answers", "Freigegebene Antworten", staleAnswers || undefined)}
          {isCiso && tabBtn("history", "Alte Fassungen")}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-6 md:px-8">
        {shown === "history" && <OldVersions key={snap?.liveVersion} token={session.token} />}
        {shown === "answers" && <AnswerList session={session} snap={snap} refresh={refresh} notify={notify} onEdit={setDraft} />}
        {shown === "chunks" && (
          <div className="animate-fade-in space-y-4">
            <div className="relative max-w-md">
              <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-faint" />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Dokument, Abschnitt, Inhalt oder Hash suchen …" aria-label="Abschnitte durchsuchen" className={`${inputCls} pl-9`} />
            </div>
            {due > 0 && (
              <p className="flex items-start gap-2 rounded-lg border border-warn/30 bg-warn/5 px-3 py-2 text-xs leading-5 text-warn-fg">
                <CalendarClock size={14} className="mt-0.5 shrink-0" /> {due === 1 ? "1 Dokument wurde" : `${due} Dokumente wurden`} seit {REVIEW_MONTHS} Monaten nicht geprüft.{isCiso ? " Dokument öffnen und bestätigen, zurückziehen oder eine neue Fassung einreichen." : ""}
              </p>
            )}
            <div className="overflow-x-auto rounded-xl border border-line shadow-card">
              <table className="w-full border-separate border-spacing-0 text-xs">
                <thead>
                  <tr>
                    <th className={th}>Dokument</th>
                    <th className={th}>Abschnitt</th>
                    <th className={th}>Lesbar ab</th>
                    <th className={th}>SHA-256</th>
                    <th className={th}>Freigegeben am</th>
                    <th className={th}>Freigegeben von</th>
                  </tr>
                </thead>
                <tbody>
                  {documents.size === 0 && (
                    <tr><td colSpan={6} className="px-4 py-10 text-center text-faint">Keine Dokumente gefunden.</td></tr>
                  )}
                  {[...documents].sort(([a], [b]) => Number(reviewDue(snap?.lastReviews?.[b])) - Number(reviewDue(snap?.lastReviews?.[a]))).map(([name, sections]) => { // due ones first
                    const last = snap?.lastReviews?.[name];
                    const open = openDoc === name || !!query.trim(); // a search shows what it found
                    return (
                      <Fragment key={name}>
                        <tr onClick={() => setOpenDoc(openDoc === name ? null : name)} className="cursor-pointer hover:bg-raised/40">
                          <td className={`${td} font-mono font-medium text-fg`}>
                            <button aria-expanded={open} className="flex items-center gap-1.5 text-left">
                              {open ? <ChevronDown size={12} className="shrink-0 text-faint" /> : <ChevronRight size={12} className="shrink-0 text-faint" />} {name}
                            </button>
                            {isCiso && open && (
                              <div className="mt-2 flex flex-wrap gap-2 font-sans">
                                <Button variant="outline" disabled={busy} onClick={(e) => { e.stopPropagation(); void confirmReview(name); }}><CheckCircle2 size={13} /> Geprüft, gilt weiter</Button>
                                <Button variant="outline" onClick={(e) => { e.stopPropagation(); setReason(""); setWithdraw(name); }}><Archive size={13} /> Zurückziehen …</Button>
                              </div>
                            )}
                          </td>
                          <td className={`${td} text-muted`}>{sections.length === 1 ? "1 Abschnitt" : `${sections.length} Abschnitte`}</td>
                          <td className={td}>{[...new Set(sections.map((c) => c.minRole))].sort().map((r) => <Badge key={r} tone={roleTone(r)} className="mr-1">{r}</Badge>)}</td>
                          <td className={td} />
                          <td className={`${td} whitespace-nowrap text-muted`}>
                            {formatTime(sections[0].updatedAt)}
                            {last && last > sections[0].updatedAt && formatTime(last) !== formatTime(sections[0].updatedAt) && !query.trim() && <div className="text-faint">geprüft {formatTime(last)}</div>}
                            {reviewDue(last) && <div className="mt-1"><Badge tone="warn">Prüfung fällig</Badge></div>}
                          </td>
                          <td className={`${td} text-muted`}>{sections[0].approvedBy ?? "—"}</td>
                        </tr>
                        {open && [...sections].sort(bySection).map((c) => (
                          <FragmentRow key={c.id} open={expanded === c.id} onToggle={() => setExpanded(expanded === c.id ? null : c.id)} content={c.content} id={c.id}>
                            <td className={td} />
                            <td className={`${td} text-muted`}>{c.section}</td>
                            <td className={td}><Badge tone={roleTone(c.minRole)}>{c.minRole}</Badge></td>
                            <td className={`${td} font-mono text-faint`} title={c.sha256}>{shortHash(c.sha256)}</td>
                            <td className={`${td} text-muted`}>{formatTime(c.updatedAt)}</td>
                            <td className={`${td} text-muted`}>{c.approvedBy ?? "—"}</td>
                          </FragmentRow>
                        ))}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {session.role === "L1" && (
              <p className="flex items-center gap-1.5 text-[11px] text-faint">
                <Lock size={11} /> Abschnitte für höhere Rollen sind ausgeblendet ({(snap?.totalChunks ?? 0) - (snap?.chunks.length ?? 0)} verborgen).
              </p>
            )}
          </div>
        )}

        {shown === "audit" &&
          (!privileged ? (
            <div className="mx-auto max-w-sm space-y-3 py-20 text-center">
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl border border-line bg-surface"><Lock size={20} className="text-faint" /></div>
              <h2 className="text-base font-semibold text-fg">Audit-Log ab L2</h2>
              <p className="text-sm leading-6 text-muted">Audit-Log und Aufgaben sehen IT-Administration und CISO. Bitte dort anmelden, wo „Angemeldet als“ steht.</p>
            </div>
          ) : (
            <div className="animate-fade-in space-y-8">
              <section className="space-y-3">
                <h2 className="flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.12em] text-faint">
                  <TicketIcon size={12} /> Aufgaben ({openTickets} offen, {tickets.length} insgesamt)
                </h2>
                <div className="overflow-x-auto rounded-xl border border-line shadow-card">
                  <table className="w-full border-separate border-spacing-0 text-xs">
                    <thead>
                      <tr><th className={th}>Nummer</th><th className={th}>Typ</th><th className={th}>Titel</th><th className={th}>Erstellt von</th><th className={th}>Zeitpunkt</th><th className={th}>Status</th></tr>
                    </thead>
                    <tbody>
                      {tickets.length === 0 && <tr><td colSpan={6} className="px-4 py-8 text-center text-faint">Noch keine Aufgaben.</td></tr>}
                      {tickets.map((t) => (
                        <Fragment key={t.id}>
                          <tr
                            onClick={() => setOpenTicket(openTicket === t.id ? null : t.id)}
                            aria-expanded={openTicket === t.id}
                            className="cursor-pointer hover:bg-raised/40"
                          >
                            <td className={`${td} font-mono font-medium text-fg`}>
                              <span className="flex items-center gap-1.5">
                                {openTicket === t.id ? <ChevronDown size={12} className="text-faint" /> : <ChevronRight size={12} className="text-faint" />}
                                {t.id}
                              </span>
                              <div className="pl-[18px] font-normal text-faint">{t.queue}</div>
                            </td>
                            <td className={td}><Badge tone={t.type === "POLICY_SYNC" ? "brand" : "warn"}>{t.type === "POLICY_SYNC" ? "Widerspruch" : t.title.startsWith("Antwort prüfen") ? "Falsche Antwort?" : "Offene Frage"}</Badge></td>
                            <td className={td}>
                              <div className="text-fg">{t.title}</div>
                              <div className="mt-0.5 max-w-md text-faint">{t.description}</div>
                            </td>
                            <td className={`${td} text-muted`}>{person(t.createdBy)}</td>
                            <td className={`${td} whitespace-nowrap text-muted`}>{formatTime(t.createdAt)}</td>
                            <td className={td}><Badge tone={t.status === "resolved" ? "ok" : "warn"}>{t.status === "resolved" ? "erledigt" : "offen"}</Badge></td>
                          </tr>
                          {openTicket === t.id && (
                            <tr>
                              <td colSpan={6} className="border-b border-line bg-surface px-4 py-4">
                                <TicketDetail
                                  ticket={t}
                                  demo={!!snap?.demo}
                                  note={notes[t.id] ?? ""}
                                  onNote={(v) => setNotes((n) => ({ ...n, [t.id]: v }))}
                                  reply={replies[t.id] ?? ""}
                                  onReply={(v) => setReplies((n) => ({ ...n, [t.id]: v }))}
                                  busy={resolving === t.id}
                                  onResolve={() => void resolveTicket(t)}
                                  onAnswer={isCiso && t.type === "KNOWLEDGE_GAP" ? () => setDraft({ ticket: t, old: answerTo(t, snap?.approvedAnswers) }) : undefined}
                                />
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              <section className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-[10px] font-semibold uppercase tracking-[0.12em] text-faint">Audit-Log (neueste zuerst)</h2>
                  {snap?.integrity && (
                    snap.integrity.valid ? (
                      <Badge tone="ok"><ShieldCheck size={11} /> Hash-Kette verifiziert · {snap.integrity.entries} Einträge</Badge>
                    ) : (
                      <Badge tone="bad"><ShieldAlert size={11} /> Manipulation erkannt bei {snap.integrity.brokenAt}</Badge>
                    )
                  )}
                </div>
                <div className="overflow-x-auto rounded-xl border border-line shadow-card">
                  <table className="w-full border-separate border-spacing-0 text-xs">
                    <thead>
                      <tr>
                        <th className={th}>Zeitpunkt</th><th className={th}>Wer</th><th className={th}>Aktion</th><th className={th}>Ziel</th><th className={th}>Status</th><th className={th}>Hash</th>
                      </tr>
                    </thead>
                    <tbody>
                      {audit.map((a) => (
                        <tr key={a.id} className="hover:bg-raised/40">
                          <td className={`${td} whitespace-nowrap text-muted`}>{formatTime(a.timestamp)}</td>
                          <td className={td}>
                            <div className="text-fg">{person(a.actor)}</div>
                            <Badge tone={roleTone(a.role)} className="mt-1">{a.role}</Badge>
                          </td>
                          <td className={td}>
                            <div className="font-medium text-fg" title={a.action}>{ACTION_TEXT[a.action] ?? a.action}</div>
                            {a.detail && <div className="mt-0.5 max-w-xs break-words text-faint">{a.detail}</div>}
                          </td>
                          <td className={`${td} text-muted`}>{a.target}</td>
                          <td className={td}><Badge tone={STATUS_TONE[a.status]}>{STATUS_TEXT[a.status]}</Badge></td>
                          <td className={`${td} font-mono text-faint`} title={a.hash ? `${a.id}\nprev: ${a.prevHash}\n${a.hash}` : a.id}>{a.hash ? shortHash(a.hash) : "–"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          ))}
      </div>

      {draft && isCiso && <AnswerEditor draft={draft} session={session} snap={snap} refresh={refresh} notify={notify} onClose={() => setDraft(null)} />}
      {attestation && <AttestationSheet report={attestation} onClose={() => setAttestation(null)} />}

      <Modal
        open={withdraw !== null && isCiso}
        title="Dokument zurückziehen"
        onClose={() => setWithdraw(null)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setWithdraw(null)}>Abbrechen</Button>
            <Button variant="danger" onClick={doWithdraw} disabled={busy || reason.trim().length < 10}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <Archive size={14} />} Zurückziehen
            </Button>
          </>
        }
      >
        <p>
          <span className="break-all font-mono text-fg">{withdraw}</span> gilt danach nicht mehr und kommt in keiner Antwort mehr vor, mit allen Abschnitten.
          Der Text bleibt unter „Alte Fassungen“ für L3 lesbar. Wieder in Kraft setzen heißt: neu einreichen und freigeben.
        </p>
        <label className="block text-xs text-faint" htmlFor="withdraw-reason">Begründung (mind. 10 Zeichen, steht im Audit-Log, lesbar ab L2)</label>
        <textarea id="withdraw-reason" autoFocus value={reason} onChange={(e) => setReason(e.target.value)} rows={3} maxLength={500} className={inputCls} placeholder="z. B. Ersetzt durch die Konzernrichtlinie vom 1. Januar." />
      </Modal>

      <Modal
        open={resetOpen}
        title="Demo-Daten zurücksetzen"
        onClose={() => setResetOpen(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setResetOpen(false)}>Abbrechen</Button>
            <Button variant="danger" onClick={reset} disabled={busy}>Zurücksetzen</Button>
          </>
        }
      >
        <p>Setzt Live-Chunks, Staging-Queue und Tickets auf den Seed-Zustand zurück und startet eine neue Audit-Hash-Kette. Nur für Demo-Zwecke — außerhalb des Demo-Modus ist der Reset deaktiviert (die Hash-Kette macht Manipulationen erkennbar, verhindert sie aber nicht).</p>
      </Modal>
    </div>
  );
}

// Table row that expands to show the full chunk text.
function FragmentRow({ children, open, onToggle, content, id }: { children: React.ReactNode; open: boolean; onToggle: () => void; content: string; id: string }) {
  return (
    <>
      <tr onClick={onToggle} className="cursor-pointer hover:bg-raised/40" aria-expanded={open}>
        {children}
      </tr>
      {open && (
        <tr>
          <td colSpan={6} className="border-b border-line bg-surface px-4 py-3">
            <div className="mb-1 font-mono text-[10px] text-faint">Kennung {id}</div>
            <p className="max-w-3xl whitespace-pre-line text-[13px] leading-6 text-fg">{readableChunk(content)}</p>
          </td>
        </tr>
      )}
    </>
  );
}

// Versions that are no longer in force (L3). The text is fetched when a row is opened and dropped with this tab.
function OldVersions({ token }: { token: string | null }) {
  const [versions, setVersions] = useState<OldVersion[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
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

  const toggle = async (v: OldVersion) => {
    if (open === v.id) return setOpen(null);
    setOpen(v.id);
    setError(null);
    if (texts[v.id] || !v.intact) return;
    const r = await callApi<{ versions: OldVersion[] }>("history", { id: v.id }, token);
    if (r.ok) setTexts((t) => ({ ...t, [v.id]: r.versions[0] }));
    else setError(r.error);
  };

  return (
    <div className="animate-fade-in space-y-4">
      {error && <p role="alert" className="rounded-lg border border-bad/30 bg-bad/5 p-3 text-[13px] text-bad-fg">{error}</p>}
      <div className="overflow-x-auto rounded-xl border border-line shadow-card">
        <table className="w-full border-separate border-spacing-0 text-xs">
          <thead>
            <tr><th className={th}>Dokument</th><th className={th}>Gültig bis</th><th className={th}>Grund</th><th className={th}>Beendet von</th><th className={th}>Datei</th></tr>
          </thead>
          <tbody>
            {!versions?.length && (
              <tr><td colSpan={5} className="px-4 py-10 text-center text-faint">{versions ? "Noch keine alten Fassungen. Sie entstehen, sobald ein Dokument ersetzt oder zurückgezogen wird." : error ? "Nicht geladen." : "Wird geladen …"}</td></tr>
            )}
            {versions?.map((v) => (
              <Fragment key={v.id}>
                <tr onClick={() => void toggle(v)} className="cursor-pointer hover:bg-raised/40">
                  <td className={`${td} font-mono text-fg`}>
                    <button aria-expanded={open === v.id} className="flex items-center gap-1.5 text-left">
                      {open === v.id ? <ChevronDown size={12} className="shrink-0 text-faint" /> : <ChevronRight size={12} className="shrink-0 text-faint" />} {v.docName}
                    </button>
                  </td>
                  <td className={`${td} whitespace-nowrap text-muted`}>{formatTime(v.endedAt)}</td>
                  <td className={`${td} text-muted`}>{v.cause === "withdrawn" ? "zurückgezogen" : v.replacedBy ? <>ersetzt durch <span className="font-mono">{v.replacedBy}</span></> : "ersetzt"}</td>
                  <td className={`${td} text-muted`}>{v.endedBy}</td>
                  <td className={td}>{v.intact ? <Badge tone="ok"><ShieldCheck size={11} /> unverändert</Badge> : <Badge tone="bad"><ShieldAlert size={11} /> fehlt oder verändert</Badge>}</td>
                </tr>
                {open === v.id && (
                  <tr>
                    <td colSpan={5} className="border-b border-line bg-surface px-4 py-3">
                      {!v.intact ? (
                        <p className="text-[13px] text-bad-fg">Die Datei fehlt oder passt nicht mehr zum Audit-Log (Eintrag {v.auditId}). Ihr Text wird deshalb nicht gezeigt. Bitte aus einer Sicherung wiederherstellen.</p>
                      ) : !texts[v.id] ? (
                        <p className="text-[13px] text-faint">{error ? "Nicht geladen." : "Wird geladen …"}</p>
                      ) : !texts[v.id].intact ? (
                        <p className="text-[13px] text-bad-fg">Die Datei wurde inzwischen verändert. Ihr Text wird deshalb nicht gezeigt.</p>
                      ) : (
                        <div className="max-w-3xl space-y-3">
                          <p className="text-[11px] font-medium text-warn-fg">Nicht mehr in Kraft</p>
                          {[...(texts[v.id].chunks ?? [])].sort(bySection).map((c) => (
                            <div key={c.id}>
                              <div className="flex items-center gap-2 text-xs font-medium text-fg">{c.section} <Badge tone={roleTone(c.minRole)}>{c.minRole}</Badge></div>
                              <p className="mt-0.5 whitespace-pre-line text-[13px] leading-6 text-muted">{readableChunk(c.content)}</p>
                            </div>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// Expanded ticket: enterprise webhook payload (Jira / ServiceNow REST) + closed-loop resolve action.
function TicketDetail({ ticket: t, demo, note, onNote, reply, onReply, busy, onResolve, onAnswer }: { ticket: Ticket; demo: boolean; note: string; onNote: (v: string) => void; reply: string; onReply: (v: string) => void; busy: boolean; onResolve: () => void; onAnswer?: () => void }) {
  const resolved = t.status === "resolved";
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
      {demo && <div className="min-w-0 space-y-2">
        <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-faint">
          <Webhook size={12} /> Demo: So könnte die Meldung an Jira aussehen (wird nicht gesendet)
        </div>
        <pre className="max-h-72 overflow-auto rounded-lg border border-line bg-canvas p-3 font-mono text-[11px] leading-5 text-fg">{JSON.stringify(buildTicketPayload(t), null, 2)}</pre>
      </div>}
      <div className="space-y-2">
        <div className="text-[10px] font-semibold uppercase tracking-[0.12em] text-faint">Erledigen</div>
        {resolved ? (
          <div className="space-y-1 rounded-lg border border-ok/30 bg-ok/5 p-3 text-xs">
            <div className="flex items-center gap-1.5 font-medium text-ok-fg"><CheckCircle2 size={13} /> Als erledigt markiert</div>
            <div className="text-muted">{t.resolutionNote}</div>
            {t.reply && <div className="text-muted">Rückmeldung: „{t.reply}“</div>}
            <div className="font-mono text-[11px] text-faint">{t.resolvedBy} · {t.resolvedAt ? formatTime(t.resolvedAt) : ""}</div>
          </div>
        ) : (
          <div className="space-y-2">
            {onAnswer && (
              <>
                <Button className="w-full" onClick={onAnswer}><MessageSquareText size={14} /> Antwort für alle freigeben …</Button>
                <p className="text-[11px] leading-4 text-faint">Mit Quelle. Wer dieselbe Frage stellt, bekommt sie danach sofort. Oder nur diese Aufgabe erledigen:</p>
              </>
            )}
            <label htmlFor={`note-${t.id}`} className="block text-xs text-faint">Lösungsnotiz (steht im Audit-Log, lesbar ab L2)</label>
            <textarea id={`note-${t.id}`} value={note} onChange={(e) => onNote(e.target.value)} rows={3} maxLength={500} placeholder={t.type === "POLICY_SYNC" ? "Was wurde angepasst?" : "Was wurde geklärt?"} className={inputCls} />
            {t.receipts && (
              <>
                <label htmlFor={`reply-${t.id}`} className="block text-xs text-faint">Rückmeldung an die fragende Person (optional, ohne Anmeldung lesbar)</label>
                <textarea id={`reply-${t.id}`} value={reply} onChange={(e) => onReply(e.target.value)} rows={3} maxLength={500} className={inputCls} />
              </>
            )}
            <Button variant="success" className="w-full" disabled={busy || note.trim().length < 3} onClick={onResolve}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <CheckCircle2 size={14} />} Als erledigt markieren
            </Button>
          </div>
        )}
      </div>
    </div>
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
    <div id="nis2-print-root" role="dialog" aria-modal="true" aria-label="Audit-Bericht" className="fixed inset-0 z-[60] overflow-y-auto bg-black/60 p-4 backdrop-blur-sm">
      <style>{PRINT_CSS}</style>
      <div className="mx-auto max-w-4xl overflow-hidden rounded-xl bg-white text-zinc-900 shadow-pop print:max-w-none print:rounded-none print:shadow-none">
        <div className="flex items-center justify-between gap-3 border-b border-zinc-200 bg-zinc-50 px-4 py-3 sm:px-6 print:hidden">
          <span className="text-sm font-semibold">Audit-Bericht · Vorschau</span>
          <div className="flex items-center gap-2">
            <Button onClick={() => window.print()}><Printer size={14} /> Drucken / Als PDF speichern</Button>
            <button onClick={onClose} aria-label="Schließen" className="rounded p-1.5 text-zinc-500 hover:bg-zinc-200 hover:text-zinc-900"><X size={16} /></button>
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
