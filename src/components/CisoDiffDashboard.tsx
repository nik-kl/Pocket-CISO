"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Check, ChevronRight, UploadCloud, X } from "lucide-react";
import {
  ROLE_RANK, callApi, callApiForm, formatTime,
  type Conflict, type DiffHunk, type Role, type Session, type Snapshot, type StageStats, type StagedDiff, type SyncReport, type Ticket,
} from "@/lib/mock-store";
import { TouchedAnswers, type Touched } from "./ApprovedAnswers";
import { BackButton, Badge, Button, Choice, Folder, LinkButton, Modal, Note, READERS, Tabs, inputCls, sectionLabel } from "./ui-primitives";

interface Props {
  session: Session;
  snap: Snapshot | null;
  refresh: () => Promise<void>;
  notify: (text: string, tone?: "ok" | "bad" | "info") => void;
  engine: boolean; // the Python engine runs: only then documents can be submitted, decided and approved
  onOpenTasks: () => void;
}

const authorName = (author: string) => (author.startsWith("Auto-Connector") ? "Eingangsordner" : author.replace(/ \(L[123]\)$/, ""));

// Toast text for a watched-inbox scan.
function syncMessage(r: SyncReport): string {
  const parts: string[] = [];
  if (r.staged.length) {
    const conflicts = r.staged.reduce((n, x) => n + x.conflicts, 0);
    parts.push(`${r.staged.length} Dokument${r.staged.length === 1 ? "" : "e"} eingelesen${r.staged.length === 1 ? `: ${r.staged[0].file}` : ""}${conflicts ? `, ${conflictCount(conflicts)}` : ""}`);
  }
  if (r.failed.length) parts.push(`${r.failed.length} fehlgeschlagen, zuerst ${r.failed[0].file}: ${r.failed[0].error}`);
  return parts.length ? parts.join(". ") : "Eingangsordner geprüft, keine neuen oder geänderten Dateien";
}

// Pipeline A UI: staging queue → semantic diff → mandatory conflict resolution → CISO sign-off (real merge via /api/v1).
export default function CisoDiffDashboard({ session, snap, refresh, notify, engine, onOpenTasks }: Props) {
  const diffs = snap?.diffs ?? [];
  const [selectedId, setSelectedId] = useState("");
  const [overrides, setOverrides] = useState<Record<string, boolean>>({});
  const [overrideReasons, setOverrideReasons] = useState<Record<string, string>>({});
  const [roles, setRoles] = useState<Record<string, Role>>({}); // reading role chosen per draft; none = as staged
  const [roleReasons, setRoleReasons] = useState<Record<string, string>>({});
  const [reasonAsked, setReasonAsked] = useState<Record<string, boolean>>({}); // the server knows more reasons, e.g. a withdrawn version
  const [rejectOpen, setRejectOpen] = useState(false);
  const [stageOpen, setStageOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [toCheck, setToCheck] = useState<Touched[]>([]); // approved answers that released documents may contradict, until L3 has looked
  const [done, setDone] = useState(""); // what was just decided, stays until the next document is opened

  // Imports also run in the background and other people decide too: keep the list current while it is open.
  useEffect(() => {
    const t = setInterval(() => void refresh(), 15_000);
    return () => clearInterval(t);
  }, [refresh]);

  // Falls back to the first pending diff when the selection no longer exists (merged / not loaded yet).
  const selected = diffs.find((d) => d.id === selectedId) ?? diffs.find((d) => d.status === "pending") ?? diffs[0];

  const canApprove = session.role === "L3";
  const pending = diffs.filter((d) => d.status === "pending");
  const elsewhere = (snap?.pendingCount ?? 0) - pending.length; // L2 does not see new documents from the inbox
  const rejected = diffs.filter((d) => d.status === "rejected");
  // A conflict only counts as handled once its Sync-Ticket is resolved; one with a `kind` never is, only an override releases it (the server enforces the same rule).
  const openConflicts = selected?.conflicts.filter((c) => c.kind || c.status === "open" || !c.ticketResolved) ?? [];
  const override = !!(selected && overrides[selected.id]);
  const overrideReason = (selected && overrideReasons[selected.id]) || "";

  const syncTicket = async (c: Conflict) => {
    if (!selected) return;
    setBusy(c.id);
    const r = await callApi<{ ticket: Ticket }>("create_sync_ticket", { diffId: selected.id, conflictId: c.id }, session.token);
    setBusy(null);
    if (r.ok) notify(`Aufgabe ${r.ticket.id} für ${c.docName} angelegt.`, "ok");
    else notify(r.error, "bad");
    await refresh();
  };

  // Only a new document gets its reading role here (the inbox stages all of them as L2); an existing one is resubmitted with the new role.
  const isNewDoc = !!selected && !selected.replacesDoc && selected.hunks.every((h) => !h.oldChunkId && !h.oldMinRole);
  const stagedRole = (selected?.hunks ?? []).reduce<Role>((r, h) => (ROLE_RANK[h.minRole] > ROLE_RANK[r] ? h.minRole : r), "L1");
  const readRole = (selected && roles[selected.id]) || stagedRole;
  const roleReason = (selected && roleReasons[selected.id]) || "";

  // Names cannot tell a new version from another document: L3 decides. An update under the same name needs no question.
  const sameName = selected?.replacesDoc?.toLowerCase() === selected?.docName.toLowerCase();
  const similar = (canApprove && selected?.status === "pending" && !sameName && selected.similarDocs) || [];
  const undecided = similar.some((n) => n !== selected?.replacesDoc && !selected?.ownBeside?.includes(n));
  const similarRole = (snap?.chunks ?? []).filter((c) => similar.includes(c.docName)).reduce<Role>((r, c) => (ROLE_RANK[c.minRole] > ROLE_RANK[r] ? c.minRole : r), "L1");
  const needsReason = isNewDoc && !undecided && openConflicts.length === 0 && ROLE_RANK[readRole] < ROLE_RANK[similarRole];
  const mayGiveReason = needsReason || (isNewDoc && openConflicts.length === 0 && (ROLE_RANK[readRole] < ROLE_RANK[stagedRole] || !!(selected && reasonAsked[selected.id])));
  const mergeBlocked = undecided || (openConflicts.length > 0 && (!override || overrideReason.trim().length < 10)) || (needsReason && roleReason.trim().length < 10);

  const decide = async (replaces: string | null) => {
    if (!selected) return;
    setBusy("decide");
    const r = await callApi<{ diff: StagedDiff }>("decide_replacement", { diffId: selected.id, replaces, beside: similar }, session.token);
    if (!r.ok) notify(r.error, "bad");
    await refresh();
    setBusy(null);
  };

  const approve = async () => {
    if (!selected) return;
    setBusy("approve");
    const r = await callApi<{ merged: number; superseded: number; docName: string }>("approve", { diffId: selected.id, override, overrideReason: openConflicts.length ? overrideReason : roleReason, ...(isNewDoc ? { minRole: readRole } : {}) }, session.token);
    if (!r.ok && r.code === "ROLE_REASON_REQUIRED") setReasonAsked((x) => ({ ...x, [selected.id]: true }));
    if (r.ok) setToCheck([...left.filter((t) => !touched.some((x) => x.answer.id === t.answer.id)), ...touched]);
    if (r.ok) setDone(`${r.docName} gilt ab sofort. Antworten beruhen jetzt auf diesem Text.`);
    else notify(r.error, "bad");
    await refresh(); // the next draft comes up; the button stays off until then, so a double click never approves it
    setBusy(null);
  };

  const syncInbox = async () => {
    setBusy("sync");
    const r = await callApi<{ report: SyncReport }>("sync_inbox", {}, session.token);
    setBusy(null);
    if (!r.ok) {
      notify(r.error, r.code === "STILL_RUNNING" ? "info" : "bad");
      return;
    }
    const tone = r.report.failed.length ? "bad" : r.report.staged.length ? "ok" : "info";
    notify(syncMessage(r.report), tone);
    await refresh(); // select only after the new diff is part of the snapshot
    if (r.report.staged[0]) open(r.report.staged[0].diffId);
  };

  const reject = async () => {
    if (!selected) return;
    setBusy("reject");
    const r = await callApi("reject", { diffId: selected.id, reason: reason.trim() }, session.token);
    setBusy(null);
    if (r.ok) {
      setRejectOpen(false);
      setReason("");
      setSelectedId("");
      setDone(`${selected.docName} ist abgelehnt. Es gilt nicht.`);
    } else notify(r.error, "bad");
    await refresh();
  };

  const open = (id: string) => {
    setSelectedId(id);
    setDone("");
    window.scrollTo(0, 0);
  };
  const picked = diffs.some((d) => d.id === selectedId); // a phone shows either the list or the document

  // approved answers about the same thing as this draft: nothing ends them, so the CISO looks
  const inForce = (id: string) => snap?.approvedAnswers?.find((a) => a.id === id && a.state === "valid");
  const touched = (selected?.touchedAnswers ?? []).flatMap((t) => {
    const answer = inForce(t.id);
    return answer ? [{ answer, sections: selected!.hunks.filter((h) => t.hunkIds.includes(h.id)).map((h) => ({ section: h.section, content: h.newContent })) }] : [];
  });
  const left = toCheck.filter((t) => inForce(t.answer.id)); // a changed or ended one is done

  // the one thing that comes next, in the order of the page
  const todo = !selected ? "" : !engine ? "Freigeben geht erst wieder, wenn die KI-Engine läuft."
    : undecided ? "Offen: Ersetzt es ein bestehendes Dokument?"
    : openConflicts.length && !override ? (openConflicts.length === 1 ? "Offen: 1 Punkt klären, siehe oben." : `Offen: ${openConflicts.length} Punkte klären, siehe oben.`)
    : mergeBlocked ? "Offen: Begründung, mindestens 10 Zeichen."
    : "";
  const liveDocs = [...new Set((snap?.chunks ?? []).map((c) => c.docName))].sort((a, b) => a.localeCompare(b, "de"));
  const reasonNote = "Steht danach im Protokoll. IT und CISO können sie lesen.";

  return (
    <div className="lg:grid lg:grid-cols-[320px_minmax(0,1fr)] lg:gap-12">
      <section className={picked ? "hidden lg:block" : ""}>
        <h1 className="text-[28px] font-semibold leading-tight tracking-tight md:text-[34px]">Freigabe</h1>
        <p className="mb-5 mt-2 text-muted">
          {pending.length ? `${pending.length === 1 ? "1 Dokument wartet" : `${pending.length} Dokumente warten`} auf ${canApprove ? "Ihre Entscheidung" : "die Entscheidung des CISO"}.` : !elsewhere && "Nichts wartet auf Freigabe."}
          {elsewhere > 0 && ` ${pending.length ? "Dazu " : ""}${elsewhere === 1 ? "1 Dokument, das" : `${elsewhere} Dokumente, die`} nur der CISO sieht, bis er entschieden hat, wer sie lesen darf.`}
        </p>
        {done && !picked && <Note tone="ok" role="status" className="mb-5">{done}</Note>}
        {left.length > 0 && (
          <div className="mb-6" data-testid="to-check">
            <h2 className="text-lg font-semibold">{left.length === 1 ? "Passt diese Antwort noch?" : "Passen diese Antworten noch?"}</h2>
            <p className="mb-3 text-base text-muted">{left.length === 1 ? "Sie gilt" : "Sie gelten"} weiter, auch neben dem neuen Dokument.</p>
            <TouchedAnswers items={left} session={session} snap={snap} refresh={refresh} notify={notify} />
            <Button variant="outline" className="mt-3 w-full" onClick={() => setToCheck([])}>{left.length === 1 ? "Ja, sie passt noch" : "Ja, alle passen noch"}</Button>
          </div>
        )}
        <Queue diffs={pending} selected={selected?.id} onOpen={open} />
        <div className="mt-6 grid gap-2.5">
          <Button variant="outline" disabled={!engine} onClick={() => setStageOpen(true)}>Dokument einreichen</Button>
          <Button variant="outline" onClick={() => void syncInbox()} disabled={!engine || busy === "sync"} title="Liest neue und geänderte Dateien aus dem Ordner data/inbox/">
            {busy === "sync" ? "Wird gelesen …" : "Eingangsordner lesen"}
          </Button>
        </div>
        {rejected.length > 0 && (
          <div className="mt-8">
            <h2 className="mb-2 text-lg font-semibold">Abgelehnt</h2>
            <Queue diffs={rejected} selected={selected?.id} onOpen={open} />
          </div>
        )}
      </section>

      {selected && (
        <section className={`min-w-0 ${picked ? "" : "hidden lg:block"}`} key={selected.id}>
          <BackButton onClick={() => setSelectedId("")} className="lg:hidden">Alle Dokumente</BackButton>
          <Folder name={selected.docName} testId="draft">
            <p className="text-base text-muted [overflow-wrap:anywhere]">
              Eingereicht am {formatTime(selected.uploadedAt)}, {authorName(selected.author)}.{!isNewDoc && ` Lesen dürfen es: ${READERS[stagedRole]}.`}
            </p>
            {selected.status === "rejected" && (
              <Note tone="bad" className="mt-4">
                Abgelehnt{selected.decidedAt ? ` am ${formatTime(selected.decidedAt)}` : ""}. Es gilt nicht.{selected.decisionNote && ` Begründung: ${selected.decisionNote}`}
              </Note>
            )}
            {!!selected.scannedPages?.length && (
              <Note tone="warn" role="note" data-testid="scanned" className="mt-4">
                {scannedText(selected.scannedPages)} Was dort steht, fehlt in diesem Entwurf und nach der Freigabe auch in den Antworten. Bitte das PDF mit einer Texterkennung (OCR) behandeln und erneut einreichen, falls dort Regeln stehen.
              </Note>
            )}
            {!!selected.unreadablePages?.length && (
              <Note tone="warn" role="note" data-testid="unreadable" className="mt-4">
                {unreadableText(selected.unreadablePages)} Antworten können dort unvollständig sein. Bitte das PDF neu exportieren oder mit einer Texterkennung (OCR) behandeln und erneut einreichen, falls dort Regeln stehen.
              </Note>
            )}
            {!!selected.unsureTablePages?.length && (
              <Note tone="warn" role="note" data-testid="unsure-table" className="mt-4">{unsureTableText(selected.unsureTablePages)} Bitte mit dem Dokument vergleichen.</Note>
            )}
            {!!(selected.struckText || selected.crossedText) && <Note tone="warn" role="note" data-testid="struck" className="mt-4">{struckNote(selected)} Bitte mit dem Dokument vergleichen.</Note>}

            {canApprove && selected.status === "pending" && !sameName ? (
              <Step title="Ersetzt es ein bestehendes Dokument?" open={undecided} testId="replacement">
                {similar.length > 0 && <p className="mb-3 text-base text-muted">{similar.length === 1 ? "Ein ähnliches Dokument ist" : `${similar.length} ähnliche Dokumente sind`} in Kraft.</p>}
                <fieldset className="grid gap-2.5" disabled={!engine || busy !== null}>
                  <legend className="sr-only">Ersetzt es ein bestehendes Dokument?</legend>
                  {[...new Set([...similar, ...(selected.replacesDoc ? [selected.replacesDoc] : [])])].map((name) => (
                    <Choice key={name} name="replaces" checked={!undecided && selected.replacesDoc === name} onChange={() => void decide(name)} title="Ja, es ist die neue Fassung">
                      {name} gilt dann nicht mehr. Der CISO kann es weiter lesen.
                    </Choice>
                  ))}
                  <Choice name="replaces" checked={!undecided && !selected.replacesDoc} onChange={() => void decide(null)} title="Nein, es ist ein eigenes Dokument">
                    {similar.length ? "Beide gelten nebeneinander." : "Es gilt zusätzlich zum heutigen Bestand."}
                  </Choice>
                </fieldset>
                {/* also for a document whose old version has quite another name */}
                {liveDocs.length > 0 && (
                  <details className="mt-1">
                    <summary className="min-h-11 py-2 text-base font-semibold text-brand">Es ersetzt ein anderes Dokument</summary>
                    <label htmlFor="replaces-doc" className="mb-1.5 block text-base">Welches?</label>
                    <select id="replaces-doc" value="" disabled={!engine || busy !== null} onChange={(e) => void decide(e.target.value)} className={inputCls}>
                      <option value="" disabled>Bitte wählen</option>
                      {liveDocs.map((n) => <option key={n}>{n}</option>)}
                    </select>
                  </details>
                )}
                {busy === "decide" && <p role="status" className="mt-3 text-base text-muted">Das Dokument wird neu verglichen …</p>}
              </Step>
            ) : (
              <Step title={selected.replacesDoc ? "Ersetzt ein bestehendes Dokument" : "Neues Dokument"}>
                <p className="[overflow-wrap:anywhere]">{sameName ? "Der Dateiname ist gleich, deshalb löst es die bisherige Fassung ab." : selected.replacesDoc ? `${selected.replacesDoc} gilt nach der Freigabe nicht mehr.` : "Es ersetzt nichts."}</p>
              </Step>
            )}

            <Step title={isNewDoc ? "Was steht darin?" : "Was ändert sich?"}>
              <Changes diff={selected} snap={snap} />
            </Step>

            {selected.conflicts.length > 0 && (
              <Step title={selected.conflicts.some((c) => c.kind) ? "Das muss geklärt werden" : selected.conflicts.length === 1 ? "Widerspruch zu einem anderen Dokument" : `${selected.conflicts.length} Widersprüche zu anderen Dokumenten`}
                open={selected.status === "pending" && openConflicts.length > 0 && !(override && overrideReason.trim().length >= 10)}>
                <div className="space-y-5">
                  {selected.conflicts.map((c) => (
                    <ConflictCard
                      key={c.id}
                      conflict={c}
                      stagedRule={(selected.hunks.find((h) => h.id === c.hunkId) ?? (selected.hunks.length === 1 ? selected.hunks[0] : null))?.newContent ?? "Siehe Änderungen oben."}
                      onTicket={canApprove && selected.status === "pending" && !undecided ? () => void syncTicket(c) : undefined}
                      busy={busy === c.id}
                      onOpenTasks={onOpenTasks}
                    />
                  ))}
                </div>
                {canApprove && selected.status === "pending" && !undecided && openConflicts.length > 0 && (
                  <>
                    <fieldset className="mt-6 grid gap-2.5">
                      <legend className="mb-2 font-semibold">Wie weiter?</legend>
                      <Choice name="way" checked={!override} onChange={() => setOverrides((o) => ({ ...o, [selected.id]: false }))} title={openConflicts.some((c) => c.kind) ? "Noch nicht freigeben" : "Erst klären"}>
                        {openConflicts.some((c) => c.kind) ? "Das Dokument überarbeiten lassen und neu einreichen." : "Legen Sie dafür eine Aufgabe an. Freigeben geht, sobald sie erledigt ist."}
                      </Choice>
                      <Choice name="way" checked={override} onChange={() => setOverrides((o) => ({ ...o, [selected.id]: true }))} title="Trotzdem freigeben">Mit einer Begründung für das Protokoll.</Choice>
                    </fieldset>
                    {override && (
                      <Field label="Begründung" htmlFor="override-reason" hint={reasonNote} className="mt-4">
                        <textarea id="override-reason" value={overrideReason} onChange={(e) => setOverrideReasons((x) => ({ ...x, [selected.id]: e.target.value }))} placeholder="Mindestens 10 Zeichen" maxLength={500} rows={2} className={inputCls} />
                      </Field>
                    )}
                  </>
                )}
              </Step>
            )}

            {touched.length > 0 && (
              <Step title="Passen Ihre freigegebenen Antworten noch?" testId="touched-answers">
                <p className="mb-3 text-base text-muted">{touched.length === 1 ? "Diese Antwort könnte" : `Diese ${touched.length} Antworten könnten`} dasselbe Thema betreffen. Gesucht wird nach Stichwörtern, es können welche fehlen. Die Freigabe ändert an den Antworten nichts. Danach erscheinen sie noch einmal, dann lässt sich auch das neue Dokument als Quelle wählen.</p>
                <TouchedAnswers items={touched} session={session} snap={snap} refresh={refresh} notify={notify} />
              </Step>
            )}

            {canApprove && selected.status === "pending" && isNewDoc && !undecided && (
              <Step title="Wer darf es lesen?" open={(needsReason && roleReason.trim().length < 10) || undefined}>
                <fieldset className="grid gap-2.5">
                  <legend className="sr-only">Wer darf es lesen?</legend>
                  {(["L1", "L2", "L3"] as Role[]).map((x) => (
                    <Choice key={x} name="role" checked={readRole === x} onChange={() => setRoles((o) => ({ ...o, [selected.id]: x }))} title={READERS[x]}>{READER_HINT[x]}</Choice>
                  ))}
                </fieldset>
                {mayGiveReason && (
                  <Field className="mt-4" htmlFor="role-reason" label={needsReason ? "Begründung" : "Begründung, falls nötig"}
                    hint={`${needsReason ? "Ein ähnliches Dokument war stärker geschützt." : `Eingereicht für: ${READERS[stagedRole]}. Pflicht, wenn das bewusst so gewählt wurde.`} ${reasonNote}`}>
                    <textarea id="role-reason" value={roleReason} onChange={(e) => setRoleReasons((x) => ({ ...x, [selected.id]: e.target.value }))} rows={2} maxLength={500} className={inputCls} placeholder="Mindestens 10 Zeichen" />
                  </Field>
                )}
              </Step>
            )}

            <details className="mt-6 border-t border-line">
              <summary className="min-h-11 py-2.5 text-base font-semibold">Angaben zur Datei</summary>
              <p className="text-base text-muted [overflow-wrap:anywhere]">{selected.summary}<br />SHA-256: {selected.sha256}</p>
            </details>
          </Folder>

          {selected.status === "pending" && (
            <div className="sticky bottom-[var(--nav)] -mx-5 mt-4 flex flex-col gap-2.5 border-t border-line bg-surface px-5 py-3 md:mx-0 md:flex-row md:items-center md:justify-between md:gap-5 md:px-0" data-testid="decide">
              <p role="status" className="font-semibold">
                {!canApprove ? "Nur lesen: Freigeben und ablehnen darf der CISO." : todo || (openConflicts.length ? "Wird trotzdem freigegeben, mit Begründung." : isNewDoc ? `Alles geklärt. Lesen dürfen es: ${READERS[readRole]}.` : "Alles geklärt.")}
                {canApprove && !todo && touched.length > 0 && ` ${touched.length === 1 ? "1 freigegebene Antwort" : `${touched.length} freigegebene Antworten`} zum selben Thema, siehe oben.`}
              </p>
              {canApprove && (
                <div className="flex gap-2.5">
                  <Button variant="outline" className="flex-1" onClick={() => setRejectOpen(true)}>Ablehnen</Button>
                  <Button className="flex-1" disabled={!engine || mergeBlocked || busy !== null} onClick={() => void approve()}>{busy === "approve" ? "Wird freigegeben …" : "Freigeben"}</Button>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      <Modal
        open={rejectOpen}
        title="Dokument ablehnen"
        onClose={() => setRejectOpen(false)}
        footer={
          <>
            <Button variant="outline" onClick={() => setRejectOpen(false)}>Abbrechen</Button>
            <Button variant="danger" disabled={reason.trim().length < 3 || busy === "reject"} onClick={reject}>Ablehnen</Button>
          </>
        }
      >
        <p>Es geht zur Überarbeitung zurück. Was heute gilt, gilt weiter.</p>
        <Field label="Begründung" htmlFor="reject-reason" hint={reasonNote}>
          <textarea id="reject-reason" value={reason} onChange={(e) => setReason(e.target.value)} rows={3} className={inputCls} placeholder="z. B. Widerspricht dem Handbuch, bitte zuerst dort anpassen." />
        </Field>
      </Modal>

      <StageModal
        open={stageOpen}
        role={session.role}
        token={session.token}
        docs={[...new Set((snap?.chunks ?? []).map((c) => c.docName))]}
        onClose={() => setStageOpen(false)}
        onRunning={(text) => notify(text, "info")}
        onBatch={refresh}
        onStaged={async (diff, stats) => {
          notify(`${diff.docName} eingereicht, ${conflictCount(stats.conflicts)}.`, stats.conflicts ? "info" : "ok");
          await refresh(); // select only after the new diff is part of the snapshot
          open(diff.id);
        }}
      />
    </div>
  );
}

const READER_HINT: Record<Role, string> = { L1: "Auch ohne Anmeldung. Antworten daraus bekommt jeder.", L2: "Nur nach Anmeldung als IT-Administration oder CISO.", L3: "Nur nach Anmeldung als CISO." };
const ACCEPT = ".pdf,.docx,.md,.txt";
const MAX_BYTES = 10 * 1024 * 1024;
const STOPS_ALL = ["ENGINE_OFFLINE", "NETWORK", "FORBIDDEN"]; // the next file would fail the same way (FORBIDDEN: the session has ended)
const quoted = (texts: string[]) => texts.map((t) => `„${t}“`).join(", ");
const struckNote = (d: StagedDiff) => [
  d.struckText && `Durchgestrichener Text wurde ausgelassen: ${quoted(d.struckText)}.`,
  d.crossedText && `Durch diesen Text läuft eine Linie, er wurde übernommen: ${quoted(d.crossedText)}.`,
].filter(Boolean).join(" ");
const scannedText = (pages: number[]) => (pages.length === 1 ? `Seite ${pages[0]} ist ein Bild und wurde nicht gelesen.` : `Die Seiten ${pages.join(", ")} sind Bilder und wurden nicht gelesen.`);
const unreadableText = (pages: number[]) => `Auf ${pages.length === 1 ? `Seite ${pages[0]}` : `den Seiten ${pages.join(", ")}`} ist ein Teil der Schrift nicht lesbar. Dafür steht im Text „�“.`;
const unsureTableText = (pages: number[]) => `In einer Tabelle auf ${pages.length === 1 ? `Seite ${pages[0]}` : `den Seiten ${pages.join(", ")}`} ist nicht eindeutig, zu welcher Überschrift manche Werte gehören. Diese Werte stehen hier ohne Überschrift.`;
const conflictCount = (n: number) => (n === 1 ? "1 Konflikt" : `${n} Konflikte`);

function StageModal({
  open, role, token, docs, onClose, onStaged, onBatch, onRunning,
}: {
  open: boolean;
  role: Role;
  token: string | null;
  docs: string[];
  onClose: () => void;
  onStaged: (diff: StagedDiff, stats: StageStats) => Promise<void>;
  onBatch: () => Promise<unknown>;
  onRunning: (text: string) => void;
}) {
  const [tab, setTab] = useState<"file" | "text">("file");
  const [files, setFiles] = useState<File[]>([]);
  const [batch, setBatch] = useState<{ name: string; text: string; bad?: boolean }[]>([]); // several files: one line each
  const [stopping, setStopping] = useState(false);
  const stop = useRef(false);
  const [drag, setDrag] = useState(false);
  const [title, setTitle] = useState("");
  const [targetDoc, setTargetDoc] = useState("");
  const [newText, setNewText] = useState("");
  const [replaces, setReplaces] = useState("");
  const [minRole, setMinRole] = useState<Role | null>(null); // chosen on purpose, never preset
  const [phase, setPhase] = useState<"form" | "scanning" | "done">("form");
  const [result, setResult] = useState<{ diff: StagedDiff; stats: StageStats } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setTab("file"); setFiles([]); setBatch([]); setTitle(""); setTargetDoc(""); setNewText(""); setReplaces(""); setMinRole(null);
      setPhase("form"); setResult(null); setError(null);
    }
  }, [open]);

  const pick = (list: FileList | null) => {
    const all = Array.from(list ?? []);
    if (!all.length) return;
    const wrong = all.filter((f) => !/\.(pdf|docx|md|txt)$/i.test(f.name));
    const large = all.filter((f) => !wrong.includes(f) && f.size > MAX_BYTES);
    setError([
      wrong.length ? `Nur .pdf, .docx, .md und .txt werden unterstützt: ${wrong.map((f) => f.name).join(", ")}` : "",
      large.length ? `Größer als 10 MB: ${large.map((f) => f.name).join(", ")}` : "",
    ].filter(Boolean).join(" · ") || null);
    const good = all.filter((f) => !wrong.includes(f) && !large.includes(f));
    if (good.length) setFiles(good);
  };

  const canSubmit = !!minRole && (tab === "file" ? files.length > 0 : title.trim().length >= 3 && targetDoc.trim().length >= 3 && newText.trim().length >= 10);

  const send = (f: File, old = "") => {
    const fd = new FormData();
    fd.set("file", f);
    fd.set("minRole", minRole!);
    if (old) fd.set("replaces", old);
    return callApiForm<{ diff: StagedDiff; stats: StageStats }>("stage_file", fd, token);
  };

  // One after the other: the engine compares one document at a time anyway, and each result is kept even if a later file fails.
  const submitAll = async () => {
    const lines: typeof batch = [];
    const add = (name: string, text: string, bad = false) => { lines.push({ name, text, bad }); setBatch([...lines]); };
    for (const f of files) {
      if (stop.current) { add(f.name, "nicht eingereicht", true); continue; }
      let r = await send(f);
      while (!r.ok && r.code === "RATE_LIMITED" && !stop.current) {
        await new Promise((done) => setTimeout(done, 5000));
        r = await send(f);
      }
      if (r.ok) add(f.name, [r.stats.conflicts ? conflictCount(r.stats.conflicts) : "eingereicht", r.diff.scannedPages?.length ? scannedText(r.diff.scannedPages) : "", r.diff.unreadablePages?.length ? unreadableText(r.diff.unreadablePages) : "", struckNote(r.diff)].filter(Boolean).join(". "));
      else add(f.name, r.error, r.code !== "STILL_RUNNING");
      if (!r.ok && STOPS_ALL.includes(r.code)) stop.current = true;
    }
    setPhase("done");
  };

  const submit = async () => {
    setError(null);
    setPhase("scanning");
    if (tab === "file" && files.length > 1) {
      stop.current = false;
      setStopping(false);
      return submitAll();
    }
    const r =
      tab === "file"
        ? await send(files[0], replaces.trim())
        : await callApi<{ diff: StagedDiff; stats: StageStats }>("stage_policy", { title, targetDoc, newText, minRole }, token);
    if (!r.ok && r.code === "STILL_RUNNING") { // no failure: it appears in the list by itself
      onRunning(r.error);
      return onClose();
    }
    if (!r.ok) {
      setPhase("form");
      setError(r.error);
      return;
    }
    setResult(r);
    setPhase("done");
  };

  const finish = async () => {
    if (result) await onStaged(result.diff, result.stats);
    else await onBatch();
    onClose();
  };

  return (
    <Modal
      open={open}
      wide
      title="Dokument einreichen"
      onClose={phase === "scanning" ? () => undefined : phase === "done" ? finish : onClose}
      footer={
        phase === "done" ? (
          <Button onClick={finish}>{result ? "Änderungen ansehen" : "Zur Liste"}</Button>
        ) : (
          <>
            {phase === "scanning" && tab === "file" && files.length > 1 ? (
              <Button variant="outline" onClick={() => { stop.current = true; setStopping(true); }} disabled={stopping}>{stopping ? "Hält nach dieser Datei an" : "Nach dieser Datei anhalten"}</Button>
            ) : (
              <Button variant="outline" onClick={onClose} disabled={phase === "scanning"}>Abbrechen</Button>
            )}
            <Button onClick={submit} disabled={!canSubmit || phase === "scanning"}>
              {phase === "scanning" ? "Wird eingereicht …" : "Einreichen"}
            </Button>
          </>
        )
      }
    >
      {phase === "form" ? (
        <div className="space-y-5">
          <Tabs label="Quelle" value={tab} onChange={(id) => { setTab(id); setError(null); }} options={[["file", "Datei hochladen"], ["text", "Text einfügen"]]} />

          {tab === "file" ? (
            <>
              <button
                type="button"
                onClick={() => picker.current?.click()}
                onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
                onDragLeave={() => setDrag(false)}
                onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files); }}
                aria-label="Dateien auswählen oder hier ablegen"
                className={`flex w-full flex-col items-center gap-1.5 rounded-lg border-2 border-dashed px-4 py-7 text-center ${drag ? "border-brand bg-raised" : "border-line-strong hover:bg-raised"}`}
              >
                {files.length ? (
                  <>
                    <span className="max-h-40 overflow-y-auto font-semibold [overflow-wrap:anywhere]">{files.map((f) => <span key={f.name} className="block">{f.name}</span>)}</span>
                    <span className="text-base text-muted">{files.length > 1 ? `${files.length} Dateien, ` : ""}{(files.reduce((n, f) => n + f.size, 0) / 1024).toLocaleString("de-DE", { maximumFractionDigits: 1 })} KB. Zum Ändern hier klicken.</span>
                  </>
                ) : (
                  <>
                    <UploadCloud size={26} className="text-muted" aria-hidden />
                    <span className="font-semibold">Dateien auswählen oder hierher ziehen</span>
                    <span className="text-base text-muted">PDF, Word (.docx), Markdown oder Text, auch mehrere, je höchstens 10 MB</span>
                  </>
                )}
              </button>
              <input ref={picker} type="file" multiple accept={ACCEPT} className="hidden" aria-hidden tabIndex={-1} onChange={(e) => { pick(e.target.files); e.target.value = ""; }} />
              {files.length < 2 && <Field label="Ersetzt welches Dokument? (optional)" htmlFor="st-replaces" hint="Im Zweifel leer lassen. Derselbe Dateiname ersetzt die alte Fassung, bei ähnlichen Namen entscheidet der CISO.">
                <input id="st-replaces" list="live-docs" value={replaces} onChange={(e) => setReplaces(e.target.value)} className={inputCls} placeholder="Passwort_Policy_v2.docx" />
              </Field>}
            </>
          ) : (
            <>
              <Field label="Titel" htmlFor="st-title">
                <input id="st-title" value={title} onChange={(e) => setTitle(e.target.value)} className={inputCls} placeholder="z. B. Mobile-Work: Blickschutzpflicht verschärfen" />
              </Field>
              <Field label="Dokument" htmlFor="st-doc" hint="Bestehendes Dokument wählen (ergibt eine neue Fassung) oder neuen Namen eingeben.">
                <input id="st-doc" list="live-docs" value={targetDoc} onChange={(e) => setTargetDoc(e.target.value)} className={inputCls} placeholder="Mobile_Work_Policy_v2.pdf" />
              </Field>
              <Field label="Neuer Regeltext" htmlFor="st-text">
                <textarea id="st-text" value={newText} onChange={(e) => setNewText(e.target.value)} rows={5} className={inputCls} placeholder="10 bis 2.000 Zeichen. Überschriften gehen mit ## §1 Titel." />
              </Field>
            </>
          )}
          <datalist id="live-docs">{docs.map((d) => <option key={d} value={d} />)}</datalist>

          <fieldset className="grid gap-2.5">
            <legend className="mb-2 font-semibold">{tab === "file" && files.length > 1 ? "Wer darf diese Dokumente lesen?" : "Wer darf es lesen?"}</legend>
            {(["L1", "L2", "L3"] as Role[]).filter((r) => ROLE_RANK[r] <= ROLE_RANK[role]).map((r) => (
              <Choice key={r} name="st-role" checked={minRole === r} onChange={() => setMinRole(r)} title={READERS[r]}>{READER_HINT[r]}</Choice>
            ))}
          </fieldset>
          {error && <Note tone="bad" role="alert">{error}</Note>}
        </div>
      ) : (
        <div className="space-y-4" aria-live="polite">
          {phase === "scanning" && (
            <p>
              {tab === "file" && files.length > 1
                ? `Dokument ${Math.min(batch.length + 1, files.length)} von ${files.length} wird eingelesen und verglichen. Mit KI-Prüfung kann das je Dokument mehrere Minuten dauern. Bitte dieses Fenster offen lassen.`
                : "Das Dokument wird eingelesen und mit dem gültigen Bestand verglichen. Mit KI-Prüfung kann das mehrere Minuten dauern."}
            </p>
          )}
          {batch.length > 0 && (
            <ul className="max-h-72 space-y-2 overflow-y-auto rounded-lg bg-raised p-4 text-base">
              {batch.map((b) => (
                <li key={b.name} className="flex items-start gap-2">
                  {b.bad ? <X size={18} className="mt-1 shrink-0 text-bad" aria-label="Fehler" /> : <Check size={18} className="mt-1 shrink-0 text-ok" aria-label="Eingereicht" />}
                  <span className="min-w-0 [overflow-wrap:anywhere]"><strong className="font-semibold">{b.name}</strong> <span className={b.bad ? "text-bad" : ""}>{b.text}</span></span>
                </li>
              ))}
            </ul>
          )}
          {phase === "done" && result && (
            <>
              <p className="[overflow-wrap:anywhere]"><strong className="font-semibold">{result.diff.docName}</strong> ist eingereicht und wartet auf die Freigabe.</p>
              <p className="text-muted">{result.stats.chunks} Abschnitte, davon {result.stats.changed} geändert oder neu und {result.stats.unchanged} unverändert.</p>
              {!!result.diff.scannedPages?.length && <Note tone="warn">{scannedText(result.diff.scannedPages)}</Note>}
              {!!result.diff.unreadablePages?.length && <Note tone="warn">{unreadableText(result.diff.unreadablePages)}</Note>}
              {!!result.diff.unsureTablePages?.length && <Note tone="warn">{unsureTableText(result.diff.unsureTablePages)}</Note>}
              {struckNote(result.diff) && <Note tone="warn">{struckNote(result.diff)}</Note>}
              <Note tone={result.stats.conflicts ? "bad" : "ok"}>
                {result.stats.conflicts ? `${conflictCount(result.stats.conflicts)}: ${result.diff.conflicts.map((c) => c.kind ? KIND_TITLE[c.kind] : `${c.docName} ${c.section.split(" ")[0]}`).join(", ")}` : "Keine Konflikte erkannt."}
              </Note>
            </>
          )}
        </div>
      )}
    </Modal>
  );
}

function Field({ label, htmlFor, hint, className, children }: { label: string; htmlFor: string; hint?: string; className?: string; children: ReactNode }) {
  return (
    <div className={className}>
      <label htmlFor={htmlFor} className="mb-1.5 block font-semibold">{label}</label>
      {children}
      {hint && <p className="mt-1.5 text-base text-muted">{hint}</p>}
    </div>
  );
}

/** One question of the page. `open` undefined: nothing to decide here. */
function Step({ title, open, testId, children }: { title: string; open?: boolean; testId?: string; children: ReactNode }) {
  return (
    <section data-testid={testId} className="mt-6 border-t border-line pt-6">
      <header className="mb-3.5 flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5">
        <h3 className="text-xl font-semibold leading-snug tracking-tight">{title}</h3>
        {open !== undefined && <Badge tone={open ? "bad" : "ok"}>{open ? "Offen" : <><Check size={16} aria-hidden /> Geklärt</>}</Badge>}
      </header>
      {children}
    </section>
  );
}

function changes(d: StagedDiff): string {
  const gone = d.removedChunkIds?.length ?? 0;
  const changed = d.hunks.filter((h) => h.oldContent !== null).length;
  const added = d.hunks.length - changed;
  const n = (k: number) => (k === 1 ? "1 Abschnitt" : `${k} Abschnitte`);
  return [changed && `${n(changed)} geändert`, added && `${n(added)} neu`, gone && `${n(gone)} ${gone === 1 ? "entfällt" : "entfallen"}`].filter(Boolean).join(", ");
}

function Queue({ diffs, selected, onOpen }: { diffs: StagedDiff[]; selected?: string; onOpen: (id: string) => void }) {
  return (
    <ul className="divide-y divide-line border-y border-line empty:hidden">
      {diffs.map((d) => {
        const open = d.status === "pending" ? d.conflicts.filter((c) => c.kind || !c.ticketResolved).length : 0;
        return (
          <li key={d.id}>
            <button onClick={() => onOpen(d.id)} aria-current={d.id === selected || undefined} className={`flex w-full items-center gap-3 px-3 py-3.5 text-left hover:bg-raised ${d.id === selected ? "lg:bg-raised lg:shadow-[inset_4px_0_var(--brand)]" : ""}`}>
              <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                <span className="block font-semibold">{d.docName}</span>
                <span className="block text-[15px] text-muted">{changes(d)}</span>
                {open > 0 && <span className="block text-[15px] font-semibold text-bad">{conflictCount(open)}</span>}
              </span>
              <ChevronRight size={20} className="shrink-0 text-muted" aria-hidden />
            </button>
          </li>
        );
      })}
    </ul>
  );
}

const KIND_TITLE: Record<NonNullable<Conflict["kind"]>, string> = {
  truncated: "Das Dokument ist zu lang und wurde abgeschnitten",
  draft: "Das Dokument nennt sich selbst Entwurf",
  downgrade: "Mehr Personen dürften es lesen als bisher",
};

function ConflictCard({ conflict: c, stagedRule, busy, onTicket, onOpenTasks }: { conflict: Conflict; stagedRule: string; busy: boolean; onTicket?: () => void; onOpenTasks: () => void }) {
  if (c.kind) // about the document itself: no other text to compare with, and no task solves it
    return (
      <div className="rounded-lg bg-bad-soft px-4 py-3.5">
        <p className="font-semibold">{KIND_TITLE[c.kind]}</p>
        <p className="[overflow-wrap:anywhere]">{c.kind === "downgrade" ? `Bisher: ${roles(c.quote.split(" → ")[0])}. Künftig: ${roles(c.quote.split(" → ")[1])}.` : c.message}</p>
      </div>
    );
  return (
    <div data-testid="conflict">
      <div className="grid gap-3 md:grid-cols-2">
        {[["Dieses Dokument", stagedRule], [`${c.docName}, ${sectionLabel(c.section.split(" ")[0])}`, c.quote]].map(([from, text]) => (
          <div key={from} className="rounded-lg bg-bad-soft px-4 py-3.5 [overflow-wrap:anywhere]">
            <p className="mb-1 text-[15px] font-semibold">{from}</p>
            <p className="font-serif">{text}</p>
          </div>
        ))}
      </div>
      <p className="mt-2.5 text-base text-muted [overflow-wrap:anywhere]">{c.message.replace("Semantischer Konflikt erkannt: ", "")}{c.verifiedBy === "rules" && " Nach Regeln erkannt, nicht von der KI geprüft."}</p>
      {c.status === "ticket" ? (
        <p className="mt-1 flex flex-wrap items-center gap-x-4">
          <strong className={`font-semibold ${c.ticketResolved ? "text-ok" : ""}`}>Aufgabe {c.ticketId} ist {c.ticketResolved ? "erledigt" : "offen"}.</strong>
          {!c.ticketResolved && <LinkButton onClick={onOpenTasks}>Zu den Aufgaben</LinkButton>}
        </p>
      ) : onTicket && <Button variant="outline" className="mt-3" onClick={onTicket} disabled={busy}>Aufgabe anlegen</Button>}
    </div>
  );
}

const roles = (r: string) => READERS[r as Role] ?? r;

type Seg = { text: string; changed: boolean };

// Word-level LCS diff; consecutive changed words are merged into one highlighted run.
function wordDiff(a: string, b: string): { oldSegs: Seg[]; newSegs: Seg[] } {
  const x = a.split(/\s+/);
  const y = b.split(/\s+/);
  const dp = Array.from({ length: x.length + 1 }, () => new Array<number>(y.length + 1).fill(0));
  for (let i = x.length - 1; i >= 0; i--)
    for (let j = y.length - 1; j >= 0; j--) dp[i][j] = x[i] === y[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);

  const oldTok: Seg[] = [];
  const newTok: Seg[] = [];
  let i = 0;
  let j = 0;
  while (i < x.length && j < y.length) {
    if (x[i] === y[j]) {
      oldTok.push({ text: x[i++], changed: false });
      newTok.push({ text: y[j++], changed: false });
    } else if (dp[i + 1][j] >= dp[i][j + 1]) oldTok.push({ text: x[i++], changed: true });
    else newTok.push({ text: y[j++], changed: true });
  }
  while (i < x.length) oldTok.push({ text: x[i++], changed: true });
  while (j < y.length) newTok.push({ text: y[j++], changed: true });

  const merge = (toks: Seg[]) =>
    toks.reduce<Seg[]>((acc, t) => {
      const last = acc[acc.length - 1];
      if (last && last.changed === t.changed) last.text += ` ${t.text}`;
      else acc.push({ ...t });
      return acc;
    }, []);
  return { oldSegs: merge(oldTok), newSegs: merge(newTok) };
}

function Changes({ diff, snap }: { diff: StagedDiff; snap: Snapshot | null }) {
  const mixed = new Set(diff.hunks.map((h) => h.minRole)).size > 1;
  const compared = diff.hunks.some((h) => h.oldContent !== null) || !!diff.removedChunkIds?.length;
  return (
    <div className="space-y-6">
      {compared && <p className="hidden grid-cols-2 gap-8 text-[15px] font-semibold text-muted md:grid" aria-hidden><span>Bisher</span><span>Neu</span></p>}
      {diff.hunks.map((h) => <Change key={h.id} hunk={h} compared={compared} role={mixed ? READERS[h.minRole] : ""} />)}
      {(diff.removedChunkIds?.length ?? 0) > 0 && (
        <div className="space-y-6" data-testid="removed-clauses">
          {diff.removedChunkIds!.map((id) => {
            const old = snap?.chunks.find((c) => c.id === id);
            return (
              <Row key={id} title={sectionLabel(old?.section ?? id)}
                old={<del className="text-bad decoration-2">{old ? old.content : "Text für Sie nicht lesbar."}</del>}
                fresh={<span className="font-sans font-semibold text-bad">Dieser Abschnitt entfällt.</span>} />
            );
          })}
        </div>
      )}
    </div>
  );
}

function Change({ hunk: h, compared, role }: { hunk: DiffHunk; compared: boolean; role: string }) {
  const { oldSegs, newSegs } = h.oldContent !== null ? wordDiff(h.oldContent, h.newContent) : { oldSegs: null, newSegs: [{ text: h.newContent, changed: false }] };
  const words = (segs: Seg[], El: "del" | "ins", cls: string) => segs.map((x, i) => <span key={i}>{i > 0 && " "}{x.changed ? <El className={cls}>{x.text}</El> : x.text}</span>);
  return (
    <Row title={sectionLabel(h.section)} note={role && `Lesen: ${role}`}
      old={!compared ? null : oldSegs ? words(oldSegs, "del", "text-bad decoration-2") : <span className="font-sans">Gab es bisher nicht.</span>}
      fresh={words(newSegs, "ins", "rounded-sm bg-ok-soft px-0.5 font-bold text-ok no-underline")} />
  );
}

function Row({ title, note, old, fresh }: { title: string; note?: string; old: ReactNode; fresh: ReactNode }) {
  const label = "block font-sans text-[15px] font-semibold text-muted md:sr-only";
  return (
    <div className="[overflow-wrap:anywhere]">
      <h4 className="mb-1.5 font-semibold">{title}{note && <span className="font-normal text-muted"> ({note})</span>}</h4>
      <div className={old === null ? "" : "grid gap-x-8 gap-y-3 md:grid-cols-2"}>
        {old !== null && <div className="font-serif text-muted"><span className={label}>Bisher</span>{old}</div>}
        <div className="font-serif">{old !== null && <span className={label}>Neu</span>}{fresh}</div>
      </div>
    </div>
  );
}
