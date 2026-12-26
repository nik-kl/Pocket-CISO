"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Check, FileDiff, FileText, GitMerge, Loader2, Lock, Plus, RefreshCw, TicketPlus, UploadCloud, X } from "lucide-react";
import {
  ROLE_RANK, callApi, callApiForm, formatTime, shortHash,
  type Conflict, type DiffHunk, type Role, type Session, type Snapshot, type StageStats, type StagedDiff, type SyncReport, type Ticket,
} from "@/lib/mock-store";
import { Badge, Button, Modal, inputCls } from "./ui-primitives";

interface Props {
  session: Session;
  snap: Snapshot | null;
  refresh: () => Promise<void>;
  notify: (text: string, tone?: "ok" | "bad" | "info") => void;
  engine: boolean; // the Python engine runs: only then documents can be submitted, decided and approved
}

const authorName = (author: string) => (author.startsWith("Auto-Connector") ? "Eingangsordner" : author);

// Toast text for a watched-inbox scan.
function syncMessage(r: SyncReport): string {
  const parts: string[] = [];
  if (r.staged.length) {
    const conflicts = r.staged.reduce((n, x) => n + x.conflicts, 0);
    parts.push(`${r.staged.length} Dokument${r.staged.length === 1 ? "" : "e"} eingelesen${r.staged.length === 1 ? `: ${r.staged[0].file}` : ""}${conflicts ? `, ${conflicts} Konflikt${conflicts === 1 ? "" : "e"}` : ""}`);
  }
  if (r.failed.length) parts.push(`${r.failed.length} fehlgeschlagen — ${r.failed[0].file}: ${r.failed[0].error}`);
  return parts.length ? parts.join(" · ") : "Eingangsordner geprüft, keine neuen oder geänderten Dateien";
}

// Pipeline A UI: staging queue → semantic diff → mandatory conflict resolution → CISO sign-off (real merge via /api/v1).
export default function CisoDiffDashboard({ session, snap, refresh, notify, engine }: Props) {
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

  // Imports also run in the background and other people decide too: keep the list current while it is open.
  const readable = ROLE_RANK[session.role] >= ROLE_RANK.L2;
  useEffect(() => {
    if (!readable) return;
    const t = setInterval(() => void refresh(), 15_000);
    return () => clearInterval(t);
  }, [readable, refresh]);

  // Falls back to the first pending diff when the selection no longer exists (merged / not loaded yet).
  const selected = diffs.find((d) => d.id === selectedId) ?? diffs.find((d) => d.status === "pending") ?? diffs[0];

  if (!readable) {
    return (
      <div className="flex h-full items-center justify-center px-6">
        <div className="max-w-sm space-y-3 text-center">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl border border-line bg-surface">
            <Lock size={20} className="text-faint" />
          </div>
          <h2 className="text-base font-semibold tracking-tight text-fg">Freigabe ab L2</h2>
          <p className="text-sm leading-6 text-muted">Hier werden neue und geänderte Dokumente geprüft. Bitte als IT-Administration oder CISO anmelden.</p>
        </div>
      </div>
    );
  }

  const canApprove = session.role === "L3";
  const pending = diffs.filter((d) => d.status === "pending");
  const elsewhere = (snap?.pendingCount ?? 0) - pending.length; // L2 does not see new documents from the inbox
  const rejected = diffs.filter((d) => d.status === "rejected");
  // A conflict only counts as handled once its Sync-Ticket is resolved (the server enforces the same rule).
  const openConflicts = selected?.conflicts.filter((c) => c.status === "open" || !c.ticketResolved) ?? [];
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
    if (r.ok) notify(`${r.docName} ist in Kraft: ${r.merged} Abschnitt(e) neu, ${r.superseded} alte beendet.`, "ok");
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
    if (r.report.staged[0]) setSelectedId(r.report.staged[0].diffId);
  };

  const reject = async () => {
    if (!selected) return;
    setBusy("reject");
    const r = await callApi("reject", { diffId: selected.id, reason: reason.trim() }, session.token);
    setBusy(null);
    if (r.ok) {
      setRejectOpen(false);
      setReason("");
      notify(`${selected.docName} zur Überarbeitung zurückgewiesen.`, "info");
    } else notify(r.error, "bad");
    await refresh();
  };

  return (
    <div className="flex h-full flex-col overflow-hidden lg:flex-row">
      <aside className="max-h-64 shrink-0 space-y-5 overflow-y-auto border-b lg:max-h-none lg:w-80 lg:border-b-0 lg:border-r border-line bg-surface/60 p-4">
        <div className="space-y-2">
          <div className="flex items-center justify-between px-1">
            <h2 className="text-[10px] font-semibold uppercase tracking-[0.12em] text-faint">Wartet auf Freigabe</h2>
            <Badge tone="warn">{pending.length}</Badge>
          </div>
          {!engine && (
            <p role="status" className="rounded-lg border border-warn/40 bg-warn/5 px-3 py-2 text-xs leading-5 text-warn-fg" data-testid="engine-off">
              Die KI-Engine läuft nicht. Einreichen und Freigeben geht erst wieder, wenn sie läuft.
            </p>
          )}
          <Button variant="outline" className="w-full !justify-start" disabled={!engine} onClick={() => setStageOpen(true)}>
            <Plus size={14} /> Dokument einreichen
          </Button>
          <Button
            variant="outline"
            className="w-full !justify-start"
            onClick={() => void syncInbox()}
            disabled={!engine || busy === "sync"}
            title="Liest neue und geänderte Dateien aus dem Ordner data/inbox/"
          >
            <RefreshCw size={14} className={busy === "sync" ? "animate-spin" : ""} /> Eingangsordner lesen
            <span className="ml-auto font-mono text-[10px] font-normal text-faint">data/inbox/</span>
          </Button>
          {pending.length === 0 && !elsewhere && <div className="rounded-lg border border-dashed border-line-strong p-4 text-center text-xs text-faint">Nichts wartet auf Freigabe.</div>}
          {elsewhere > 0 && <p className="rounded-lg border border-dashed border-line-strong px-3 py-2 text-xs leading-5 text-faint">{pending.length ? "Dazu " : ""}{elsewhere === 1 ? "1 Dokument, das" : `${elsewhere} Dokumente, die`} nur der CISO sieht, bis er entschieden hat, wer sie lesen darf.</p>}
          {pending.map((d) => (
            <QueueItem key={d.id} diff={d} active={d.id === selected?.id} onClick={() => setSelectedId(d.id)} />
          ))}
        </div>
        {rejected.length > 0 && (
          <div className="space-y-2">
            <h2 className="px-1 text-[10px] font-semibold uppercase tracking-[0.12em] text-faint">Abgelehnt</h2>
            {rejected.map((d) => (
              <QueueItem key={d.id} diff={d} active={d.id === selected?.id} onClick={() => setSelectedId(d.id)} />
            ))}
          </div>
        )}
      </aside>

      {selected ? (
        <section className="flex h-full min-w-0 flex-1 flex-col overflow-hidden">
          <div className="flex-1 overflow-y-auto">
            <div className="animate-fade-in max-w-5xl space-y-6 p-4 md:p-8" key={selected.id}>
              <div className="overflow-hidden rounded-xl border border-line bg-surface shadow-card">
                <div className="flex flex-wrap items-center gap-2.5 border-b border-line px-5 py-4">
                  <FileDiff size={16} className="shrink-0 text-brand-fg" />
                  <h2 className="min-w-0 break-all font-mono text-sm font-semibold text-fg">{selected.docName}</h2>
                  <StatusBadge status={selected.status} />
                </div>
                <p className="px-5 pt-4 text-sm leading-6 text-muted">{selected.summary}</p>
                <dl className="grid gap-x-8 gap-y-3 px-5 py-4 text-xs xl:grid-cols-2">
                  <Meta label="Datei" value={selected.docName} mono />
                  {canApprove && selected.status === "pending" && !sameName ? (
                    <div className="flex items-center gap-3">
                      <dt className="w-32 shrink-0 text-faint"><label htmlFor="replaces-doc">Ersetzt</label></dt>
                      <dd className="min-w-0 flex-1">
                        {/* also for a document whose old version has quite another name */}
                        <select id="replaces-doc" value={undecided ? "?" : selected.replacesDoc ?? ""} disabled={!engine || busy !== null} onChange={(e) => void decide(e.target.value || null)}
                          className="w-full rounded-md border border-line bg-canvas px-2 py-1 font-mono text-xs text-fg outline-none focus:border-brand">
                          {undecided && <option value="?" disabled>noch nicht entschieden</option>}
                          <option value="">nichts, eigenes Dokument</option>
                          {[...new Set((snap?.chunks ?? []).map((c) => c.docName))].sort().map((n) => <option key={n}>{n}</option>)}
                        </select>
                      </dd>
                    </div>
                  ) : <Meta label="Ersetzt" value={selected.replacesDoc ?? "nichts, neues Dokument"} mono />}
                  <Meta label="Eingereicht von" value={authorName(selected.author)} />
                  <Meta label="Eingereicht am" value={formatTime(selected.uploadedAt)} />
                  <Meta label="SHA-256" value={shortHash(selected.sha256)} mono />
                </dl>
              </div>

              {!!selected.scannedPages?.length && (
                <div role="note" data-testid="scanned" className="flex items-start gap-2.5 rounded-xl border border-warn/40 bg-warn/5 p-4 text-sm leading-6 text-fg">
                  <AlertTriangle size={16} className="mt-1 shrink-0 text-warn-fg" />
                  <p>{scannedText(selected.scannedPages)} Was dort steht, fehlt in diesem Entwurf und nach der Freigabe auch in den Antworten. Bitte das PDF mit einer Texterkennung (OCR) behandeln und erneut einreichen, falls dort Regeln stehen.</p>
                </div>
              )}

              {!!(selected.struckText || selected.crossedText) && (
                <div role="note" data-testid="struck" className="flex items-start gap-2.5 rounded-xl border border-warn/40 bg-warn/5 p-4 text-sm leading-6 text-fg">
                  <AlertTriangle size={16} className="mt-1 shrink-0 text-warn-fg" />
                  <p>{struckNote(selected)} Bitte mit dem Dokument vergleichen.</p>
                </div>
              )}

              {similar.length > 0 && (
                <div className={`space-y-3 rounded-xl border p-4 ${undecided ? "border-warn/40 bg-warn/5" : "border-line bg-surface"}`} data-testid="replacement">
                  <div>
                    <h3 className="text-sm font-semibold text-fg" id="replacement-title">Neue Fassung oder eigenes Dokument?</h3>
                    <p className="text-xs leading-5 text-muted">
                      {similar.length === 1 ? "Ein ähnliches Dokument ist" : `${similar.length} ähnliche Dokumente sind`} in Kraft. Was ersetzt wird, gilt nach der Freigabe nicht mehr; die alte Fassung bleibt für den CISO lesbar.
                    </p>
                  </div>
                  <div role="radiogroup" aria-labelledby="replacement-title" className="flex max-h-44 flex-wrap gap-2 overflow-y-auto">
                    {[null, ...similar].map((name) => {
                      const on = !!selected.replacement && !undecided && selected.replacesDoc === name;
                      return (
                        <button key={name ?? ""} type="button" role="radio" aria-checked={on} disabled={!engine || busy !== null} onClick={() => void decide(name)}
                          className={`flex max-w-full items-center gap-1.5 rounded-lg border px-3 py-1.5 text-left text-xs transition-colors disabled:opacity-60 ${on ? "border-brand bg-brand/10 text-fg" : "border-line-strong bg-canvas text-muted hover:text-fg"}`}>
                          {on && <Check size={12} className="shrink-0" />}
                          {name === null ? "Eigenes Dokument" : <span className="break-all">Ersetzt <span className="font-mono">{name}</span></span>}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {selected.conflicts.map((c) => (
                <ConflictCallout
                  key={c.id}
                  conflict={c}
                  stagedRule={(selected.hunks.find((h) => h.id === c.hunkId) ?? (selected.hunks.length === 1 ? selected.hunks[0] : null))?.newContent ?? "Siehe Änderungen unten."}
                  stagedFile={selected.docName}
                  canAct={canApprove && selected.status === "pending"}
                  busy={busy === c.id}
                  onTicket={() => void syncTicket(c)}
                />
              ))}

              <div className="space-y-4">
                {selected.hunks.length > 0 && <h3 className="text-[10px] font-semibold uppercase tracking-[0.12em] text-faint">{changes(selected)}</h3>}
                {selected.hunks.map((h) => (
                  <DiffBlock key={h.id} hunk={h} docName={selected.docName} />
                ))}
              </div>

              {(selected.removedChunkIds?.length ?? 0) > 0 && (
                <div className="space-y-2 rounded-lg border border-bad/30 bg-bad/5 p-4" data-testid="removed-clauses">
                  <h3 className="text-[10px] font-semibold uppercase tracking-[0.12em] text-bad-fg">
                    {selected.removedChunkIds!.length === 1 ? "1 Abschnitt entfällt" : `${selected.removedChunkIds!.length} Abschnitte entfallen`} mit der Freigabe
                  </h3>
                  {selected.removedChunkIds!.map((id) => {
                    const old = snap?.chunks.find((c) => c.id === id);
                    return (
                      <p key={id} className="text-[13px] text-muted [overflow-wrap:anywhere]">
                        <span className="font-mono text-bad-fg">− {old ? `${old.docName} ${old.section}` : id}</span>
                        {old && <span className="block pl-4 text-faint">{old.content.slice(0, 220)}{old.content.length > 220 ? "…" : ""}</span>}
                      </p>
                    );
                  })}
                </div>
              )}
            </div>
          </div>

          <footer className="shrink-0 space-y-3 border-t border-line bg-surface/90 px-4 py-4 backdrop-blur md:px-8">
            {selected.status === "pending" ? (
              <>
                {canApprove && openConflicts.length > 0 && (
                  <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-warn/30 bg-warn/5 px-3 py-2.5 text-[13px] text-fg">
                    <input
                      type="checkbox"
                      checked={override}
                      onChange={(e) => setOverrides((o) => ({ ...o, [selected.id]: e.target.checked }))}
                      className="mt-0.5 h-4 w-4 accent-[var(--brand)]"
                    />
                    <span>
                      Trotz Konflikt freigeben
                      <span className="block text-[11px] text-faint">Konflikt und Begründung stehen danach im Audit-Log, lesbar ab L2.</span>
                    </span>
                  </label>
                )}
                {canApprove && openConflicts.length > 0 && override && (
                  <textarea
                    value={overrideReason}
                    onChange={(e) => setOverrideReasons((r) => ({ ...r, [selected.id]: e.target.value }))}
                    placeholder="Begründung (mind. 10 Zeichen, steht im Audit-Log, lesbar ab L2)"
                    maxLength={500}
                    rows={2}
                    className="w-full rounded-lg border border-line bg-canvas px-3 py-2 text-[13px] text-fg outline-none focus:border-brand"
                  />
                )}
                {canApprove && isNewDoc && !undecided && (
                  <div className="flex flex-wrap items-center gap-3">
                    <span className="text-xs text-muted">Wer darf dieses Dokument lesen?</span>
                    <div role="radiogroup" aria-label="Leserolle" className="inline-flex gap-1 rounded-lg border border-line bg-surface p-0.5">
                      {(["L1", "L2", "L3"] as Role[]).map((r) => (
                        <button key={r} type="button" role="radio" aria-checked={readRole === r} onClick={() => setRoles((x) => ({ ...x, [selected.id]: r }))}
                          className={`rounded-md px-3 py-1 text-xs transition-colors ${readRole === r ? "bg-canvas text-fg shadow-sm ring-1 ring-line" : "text-faint hover:text-fg"}`}>
                          {READERS[r]}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {canApprove && mayGiveReason && (
                  <textarea aria-label="Begründung für die niedrigere Leserolle" value={roleReason} onChange={(e) => setRoleReasons((x) => ({ ...x, [selected.id]: e.target.value }))} rows={2} maxLength={500} className={inputCls}
                    placeholder={needsReason ? `Ein ähnliches oder zurückgezogenes Dokument war stärker geschützt: Begründung für ${readRole} (mind. 10 Zeichen, steht im Audit-Log, lesbar ab L2)`
                      : `Eingereicht als ${stagedRole}: Begründung für ${readRole} (steht im Audit-Log, lesbar ab L2; Pflicht, wenn die Rolle bewusst gewählt wurde)`} />
                )}
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="text-xs">
                    {canApprove && undecided ? (
                      <span className="inline-flex items-center gap-1.5 text-warn-fg"><AlertTriangle size={12} className="shrink-0" /> Bitte oben entscheiden: neue Fassung oder eigenes Dokument.</span>
                    ) : !canApprove ? (
                      <span className="inline-flex items-center gap-1.5 text-warn-fg"><Lock size={12} className="shrink-0" /> Nur lesen: Freigeben und ablehnen darf der CISO.</span>
                    ) : openConflicts.length ? (
                      <span className="inline-flex items-center gap-1.5 text-warn-fg">
                        <AlertTriangle size={12} className="shrink-0" /> {openConflicts.length === 1 ? "1 offener Konflikt" : `${openConflicts.length} offene Konflikte`}: Aufgabe anlegen und erledigen oder trotzdem freigeben.
                      </span>
                    ) : selected.conflicts.length ? (
                      <span className="inline-flex items-center gap-1.5 text-ok-fg"><Check size={12} /> Alle Konflikte erledigt.</span>
                    ) : (
                      <span className="inline-flex items-center gap-1.5 text-ok-fg"><Check size={12} /> Keine Konflikte erkannt.</span>
                    )}
                  </div>
                  <div className="flex max-w-full flex-wrap gap-2">
                    <Button variant="outline" disabled={!canApprove} onClick={() => setRejectOpen(true)}>
                      <X size={14} /> Ablehnen
                    </Button>
                    <Button variant="success" className="max-w-full" disabled={!engine || !canApprove || mergeBlocked || busy !== null} onClick={() => void approve()} title="Gilt sofort: Antworten beruhen danach auf diesem Text.">
                      {busy === "approve" ? <Loader2 size={14} className="animate-spin" /> : <GitMerge size={14} className="shrink-0" />} <span className="truncate">{selected.replacesDoc && !sameName ? `Freigeben, ersetzt ${selected.replacesDoc}` : "Freigeben"}</span>
                    </Button>
                  </div>
                </div>
              </>
            ) : (
              <div className="flex items-center gap-2 text-sm text-bad-fg">
                <X size={15} /> Zur Überarbeitung zurückgewiesen
                <span className="font-mono text-xs text-faint">· {selected.decidedAt ? formatTime(selected.decidedAt) : ""}</span>
                {selected.decisionNote && <span className="text-xs text-muted">· {selected.decisionNote}</span>}
              </div>
            )}
          </footer>
        </section>
      ) : (
        <div className="flex flex-1 items-center justify-center p-6 text-center text-sm text-faint">Nichts wartet auf Freigabe. Neue Dokumente links einreichen oder in den Eingangsordner legen.</div>
      )}

      <Modal
        open={rejectOpen}
        title="Ablehnen"
        onClose={() => setRejectOpen(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setRejectOpen(false)}>Abbrechen</Button>
            <Button variant="danger" disabled={reason.trim().length < 3 || busy === "reject"} onClick={reject}>
              <X size={14} /> Ablehnen
            </Button>
          </>
        }
      >
        <label className="block text-xs text-faint" htmlFor="reject-reason">Begründung (steht im Audit-Log, lesbar ab L2)</label>
        <textarea id="reject-reason" value={reason} onChange={(e) => setReason(e.target.value)} rows={4} className={inputCls} placeholder="z. B. Widerspricht dem Handbuch, bitte zuerst dort anpassen." />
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
          setSelectedId(diff.id);
        }}
      />
    </div>
  );
}

const READERS: Record<Role, string> = { L1: "L1 · alle", L2: "L2 · IT und CISO", L3: "L3 · nur CISO" };
const ACCEPT = ".pdf,.docx,.md,.txt";
const MAX_BYTES = 10 * 1024 * 1024;
const STOPS_ALL = ["ENGINE_OFFLINE", "NETWORK", "FORBIDDEN"]; // the next file would fail the same way (FORBIDDEN: the session has ended)
const quoted = (texts: string[]) => texts.map((t) => `„${t}“`).join(", ");
const struckNote = (d: StagedDiff) => [
  d.struckText && `Durchgestrichener Text wurde ausgelassen: ${quoted(d.struckText)}.`,
  d.crossedText && `Durch diesen Text läuft eine Linie, er wurde übernommen: ${quoted(d.crossedText)}.`,
].filter(Boolean).join(" ");
const scannedText = (pages: number[]) => (pages.length === 1 ? `Seite ${pages[0]} ist ein Bild und wurde nicht gelesen.` : `Die Seiten ${pages.join(", ")} sind Bilder und wurden nicht gelesen.`);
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
      if (r.ok) add(f.name, [r.stats.conflicts ? conflictCount(r.stats.conflicts) : "eingereicht", r.diff.scannedPages?.length ? scannedText(r.diff.scannedPages) : "", struckNote(r.diff)].filter(Boolean).join(". "));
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
          <Button onClick={finish}><FileDiff size={14} /> {result ? "Änderungen ansehen" : "Zur Liste"}</Button>
        ) : (
          <>
            {phase === "scanning" && tab === "file" && files.length > 1 ? (
              <Button variant="ghost" onClick={() => { stop.current = true; setStopping(true); }} disabled={stopping}>{stopping ? "Hält nach dieser Datei an" : "Nach dieser Datei anhalten"}</Button>
            ) : (
              <Button variant="ghost" onClick={onClose} disabled={phase === "scanning"}>Abbrechen</Button>
            )}
            <Button onClick={submit} disabled={!canSubmit || phase === "scanning"}>
              {phase === "scanning" ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />} Einreichen
            </Button>
          </>
        )
      }
    >
      {phase === "form" ? (
        <div className="space-y-3">
          <div role="tablist" aria-label="Quelle" className="inline-flex rounded-lg border border-line bg-surface p-0.5">
            {([["file", "Datei hochladen"], ["text", "Text einfügen"]] as const).map(([id, label]) => (
              <button key={id} role="tab" aria-selected={tab === id} onClick={() => { setTab(id); setError(null); }}
                className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${tab === id ? "bg-canvas text-fg shadow-sm ring-1 ring-line" : "text-faint hover:text-fg"}`}>
                {label}
              </button>
            ))}
          </div>

          {tab === "file" ? (
            <>
              <button
                type="button"
                onClick={() => picker.current?.click()}
                onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
                onDragLeave={() => setDrag(false)}
                onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files); }}
                aria-label="Dateien auswählen oder hier ablegen"
                className={`flex w-full flex-col items-center gap-1.5 rounded-xl border-2 border-dashed px-4 py-7 text-center transition-colors ${drag ? "border-brand bg-brand/10" : "border-line-strong bg-surface hover:border-brand/60"}`}
              >
                {files.length ? <FileText size={22} className="text-brand-fg" /> : <UploadCloud size={22} className="text-faint" />}
                {files.length ? (
                  <>
                    <span className="max-h-32 overflow-y-auto break-all font-mono text-[13px] text-fg">{files.map((f) => <span key={f.name} className="block">{f.name}</span>)}</span>
                    <span className="text-[11px] text-faint">{files.length > 1 ? `${files.length} Dateien, ` : ""}{(files.reduce((n, f) => n + f.size, 0) / 1024).toFixed(1)} KB · klicken zum Ändern</span>
                  </>
                ) : (
                  <>
                    <span className="text-[13px] font-medium text-fg">PDF, DOCX, Markdown oder TXT hierher ziehen</span>
                    <span className="text-[11px] text-faint">oder klicken zum Auswählen · auch mehrere · je max. 10 MB</span>
                  </>
                )}
              </button>
              <input ref={picker} type="file" multiple accept={ACCEPT} className="hidden" aria-hidden tabIndex={-1} onChange={(e) => { pick(e.target.files); e.target.value = ""; }} />
              {files.length < 2 && <Field label="Ersetzt Dokument (optional)" htmlFor="st-replaces" hint="Leer lassen: Derselbe Dateiname ersetzt die alte Fassung. Bei ähnlichen Namen entscheidet der CISO.">
                <input id="st-replaces" list="live-docs" value={replaces} onChange={(e) => setReplaces(e.target.value)} className={`${inputCls} font-mono`} placeholder="Passwort_Policy_v2.docx" />
              </Field>}
            </>
          ) : (
            <>
              <Field label="Titel" htmlFor="st-title">
                <input id="st-title" value={title} onChange={(e) => setTitle(e.target.value)} className={inputCls} placeholder="z. B. Mobile-Work: Blickschutzpflicht verschärfen" />
              </Field>
              <Field label="Dokument" htmlFor="st-doc" hint="Bestehendes Dokument wählen (ergibt eine neue Fassung) oder neuen Namen eingeben.">
                <input id="st-doc" list="live-docs" value={targetDoc} onChange={(e) => setTargetDoc(e.target.value)} className={`${inputCls} font-mono`} placeholder="Mobile_Work_Policy_v2.pdf" />
              </Field>
              <Field label="Neuer Regeltext" htmlFor="st-text">
                <textarea id="st-text" value={newText} onChange={(e) => setNewText(e.target.value)} rows={5} className={inputCls} placeholder="Neuer Regeltext — optional mit ## §1 Überschriften (10 bis 2.000 Zeichen)" />
              </Field>
            </>
          )}
          <datalist id="live-docs">{docs.map((d) => <option key={d} value={d} />)}</datalist>

          <div>
            <div className="mb-1 text-xs font-medium text-faint">{tab === "file" && files.length > 1 ? "Wer darf diese Dokumente lesen? Gilt für alle ausgewählten (bitte wählen)" : "Wer darf das lesen? (bitte wählen)"}</div>
            <div role="radiogroup" aria-label="Leserolle" className="inline-flex gap-1 rounded-lg border border-line bg-surface p-0.5">
              {(["L1", "L2", "L3"] as Role[]).map((r) => {
                const disabled = ROLE_RANK[r] > ROLE_RANK[role];
                return (
                  <button key={r} type="button" role="radio" aria-checked={minRole === r} disabled={disabled} onClick={() => setMinRole(r)}
                    className={`rounded-md px-3 py-1 font-mono text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${minRole === r ? "bg-canvas text-fg shadow-sm ring-1 ring-line" : "text-faint hover:text-fg"}`}>
                    {READERS[r]}
                  </button>
                );
              })}
            </div>
          </div>
          {error && <p role="alert" className="text-xs font-medium text-bad-fg">{error}</p>}
        </div>
      ) : (
        <div className="space-y-4" aria-live="polite">
          {phase === "scanning" && (
            <p className="flex items-start gap-2.5 text-[13px]">
              <Loader2 size={15} className="mt-1 shrink-0 animate-spin text-brand-fg" />
              {tab === "file" && files.length > 1
                ? `Dokument ${Math.min(batch.length + 1, files.length)} von ${files.length} wird eingelesen und verglichen. Mit KI-Prüfung kann das je Dokument mehrere Minuten dauern. Bitte dieses Fenster offen lassen.`
                : "Das Dokument wird eingelesen und mit dem gültigen Bestand verglichen. Mit KI-Prüfung kann das mehrere Minuten dauern."}
            </p>
          )}
          {batch.length > 0 && (
            <ul className="max-h-72 space-y-1.5 overflow-y-auto rounded-lg border border-line bg-surface p-3.5 text-xs">
              {batch.map((b) => (
                <li key={b.name} className="flex items-start gap-2">
                  {b.bad ? <X size={13} className="mt-0.5 shrink-0 text-bad-fg" /> : <Check size={13} className="mt-0.5 shrink-0 text-ok-fg" />}
                  <span className="min-w-0"><span className="break-all font-mono text-fg">{b.name}</span> <span className={b.bad ? "text-bad-fg" : "text-muted"}>{b.text}</span></span>
                </li>
              ))}
            </ul>
          )}
          {phase === "done" && result && (
            <div className="space-y-2 rounded-lg border border-line bg-surface p-3.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone="ok"><Check size={10} /> Eingereicht</Badge>
                <Badge>{result.stats.chunks} Abschnitte</Badge>
                <Badge tone="brand">{result.stats.changed} geändert/neu</Badge>
                <Badge>{result.stats.unchanged} unverändert</Badge>
                <Badge tone={result.stats.conflicts ? "bad" : "ok"}>{result.stats.conflicts} Konflikt{result.stats.conflicts === 1 ? "" : "e"}</Badge>
              </div>
              {!!result.diff.scannedPages?.length && <p className="text-xs text-warn-fg">{scannedText(result.diff.scannedPages)}</p>}
              {struckNote(result.diff) && <p className="text-xs text-warn-fg">{struckNote(result.diff)}</p>}
              <p className="font-mono text-[11px] text-muted">{result.diff.docName} · SHA-256 {result.diff.sha256.slice(0, 16)}…</p>
              {result.diff.conflicts.length > 0 && (
                <ul className="space-y-1 border-t border-line pt-2 text-xs text-warn-fg">
                  {result.diff.conflicts.map((c) => (
                    <li key={c.id} className="flex items-start gap-1.5"><AlertTriangle size={12} className="mt-0.5 shrink-0" /> <span className="font-mono">{c.docName} {c.section.split(" ")[0]}</span></li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

function Field({ label, htmlFor, hint, children }: { label: string; htmlFor: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      <label htmlFor={htmlFor} className="mb-1 block text-xs font-medium text-faint">{label}</label>
      {children}
      {hint && <p className="mt-1 text-[11px] text-faint">{hint}</p>}
    </div>
  );
}

function StatusBadge({ status }: { status: StagedDiff["status"] }) {
  return status === "rejected" ? <Badge tone="bad"><X size={11} /> Abgelehnt</Badge> : <Badge tone="warn">Wartet</Badge>;
}

function Meta({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-baseline gap-3">
      <dt className="w-32 shrink-0 text-faint">{label}</dt>
      <dd className={`min-w-0 break-all text-fg ${mono ? "font-mono" : ""}`}>{value}</dd>
    </div>
  );
}

function changes(d: StagedDiff): string {
  const gone = d.removedChunkIds?.length ?? 0;
  const parts = [d.hunks.length ? `${d.hunks.length} geändert oder neu` : "", gone ? `${gone} entfallen` : ""];
  return parts.filter(Boolean).join(", ");
}

function QueueItem({ diff, active, onClick }: { diff: StagedDiff; active: boolean; onClick: () => void }) {
  const open = diff.conflicts.filter((c) => c.status === "open").length;
  return (
    <button
      onClick={onClick}
      aria-current={active}
      className={`w-full rounded-lg border p-3.5 text-left transition-colors ${active ? "border-line-strong bg-raised" : "border-line bg-canvas hover:border-line-strong hover:bg-raised/50"}`}
    >
      <div className="truncate font-mono text-[13px] font-medium text-fg">{diff.docName}</div>
      <div className="mt-1 truncate text-[11px] text-faint">{authorName(diff.author)}</div>
      <div className="font-mono text-[11px] text-faint">{formatTime(diff.uploadedAt)}</div>
      <div className="mt-2.5 flex flex-wrap gap-1.5">
        <StatusBadge status={diff.status} />
        {diff.conflicts.length > 0 && diff.status === "pending" && (
          open > 0 ? <Badge tone="bad"><AlertTriangle size={10} /> {open === 1 ? "1 Konflikt" : `${open} Konflikte`}</Badge> : <Badge tone="ok"><Check size={10} /> Als Aufgabe angelegt</Badge>
        )}
        <Badge>{changes(diff)}</Badge>
      </div>
    </button>
  );
}

function ConflictCallout({
  conflict: c, stagedRule, stagedFile, canAct, busy, onTicket,
}: { conflict: Conflict; stagedRule: string; stagedFile: string; canAct: boolean; busy: boolean; onTicket: () => void }) {
  const addressed = c.status === "ticket";
  return (
    <div role="alert" className={`overflow-hidden rounded-lg border ${addressed ? "border-ok/30 bg-ok/5" : "border-warn/30 bg-warn/5"}`}>
      <div className="flex flex-wrap items-center gap-2 px-4 py-3">
        <AlertTriangle size={15} className={addressed ? "text-ok-fg" : "text-warn-fg"} />
        <span className="text-sm font-semibold text-fg">Widerspruch zu einem gültigen Dokument</span>
        <Badge tone={c.severity === "high" ? "bad" : "warn"}>{c.severity === "high" ? "schwer" : "mittel"}</Badge>
        {c.verifiedBy && <Badge tone="brand">{c.verifiedBy === "llm+rules" ? "von KI und Regeln erkannt" : c.verifiedBy === "llm" ? "von KI erkannt" : "nach Regeln erkannt"}</Badge>}
        {addressed && <Badge tone="ok"><Check size={10} /> Aufgabe {c.ticketId}{c.ticketResolved ? " · erledigt" : ""}</Badge>}
        <Badge className="ml-auto font-mono">Ähnlichkeit {c.similarity.toFixed(2)}</Badge>
      </div>
      <p className="px-4 pb-3 text-[13px] leading-6 text-muted">{c.message}</p>
      <table className="w-full border-t border-line text-xs">
        <tbody className="divide-y divide-line">
          <tr>
            <th scope="row" className="w-28 bg-canvas/50 sm:w-44 px-4 py-2.5 text-left align-top font-medium text-faint">Neuer Text</th>
            <td className="px-4 py-2.5 text-fg [overflow-wrap:anywhere]">
              <span className="block font-mono text-[11px] text-ok-fg">{stagedFile}</span>
              {stagedRule}
            </td>
          </tr>
          <tr>
            <th scope="row" className="bg-canvas/50 px-4 py-2.5 text-left align-top font-medium text-faint">Gültiger Text</th>
            <td className="px-4 py-2.5 text-fg [overflow-wrap:anywhere]">
              <span className="block font-mono text-[11px] text-bad-fg">{c.docName}, {c.section.split(" ")[0]}</span>
              {c.quote}
            </td>
          </tr>
        </tbody>
      </table>
      {!addressed && canAct && (
        <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-3">
          <span className="text-[11px] text-faint">Aufgabe zum Anpassen anlegen oder unten trotz Konflikt freigeben.</span>
          <Button variant="outline" onClick={onTicket} disabled={busy}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <TicketPlus size={14} />} Aufgabe anlegen
          </Button>
        </div>
      )}
    </div>
  );
}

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

function DiffBlock({ hunk: h, docName }: { hunk: DiffHunk; docName: string }) {
  const hasOld = h.oldContent !== null;
  const { oldSegs, newSegs } = hasOld ? wordDiff(h.oldContent!, h.newContent) : { oldSegs: [], newSegs: [{ text: h.newContent, changed: false }] };
  return (
    <div className="overflow-hidden rounded-lg border border-line font-mono text-sm shadow-card">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-line bg-surface px-4 py-2 text-xs text-muted">
        <span className="min-w-0 [overflow-wrap:anywhere]">{h.section}</span>
        <span className="min-w-0 break-all text-faint">
          {h.oldDocName ?? "neu"} <span className="text-line-strong">→</span> {docName}
        </span>
      </div>
      {hasOld && <DiffRow kind="old" segs={oldSegs} meta={`${h.oldDocName} · ${h.oldSection?.split(" ")[0]} · gültig`} />}
      <DiffRow kind="new" segs={newSegs} meta={`${docName} · ${h.section.split(" ")[0]} · neu · lesbar ab ${h.minRole}`} />
    </div>
  );
}

function DiffRow({ kind, segs, meta }: { kind: "old" | "new"; segs: Seg[]; meta: string }) {
  const isOld = kind === "old";
  const tone = isOld
    ? { row: "bg-bad/10 border-bad text-bad-fg", mark: "bg-bad/25" }
    : { row: "bg-ok/10 border-ok text-ok-fg", mark: "bg-ok/25" };
  return (
    <div className={`grid grid-cols-[1.75rem_1fr] border-l-2 ${tone.row}`}>
      <span className="select-none py-2.5 text-center leading-6">{isOld ? "−" : "+"}</span>
      <div className="min-w-0 py-2.5 pr-4">
        <p className="text-[13px] leading-6 [overflow-wrap:anywhere]">
          {segs.map((s, i) => (
            <span key={i}>
              {i > 0 && " "}
              {s.changed ? <mark className={`rounded px-1 text-inherit ${tone.mark}`}>{s.text}</mark> : s.text}
            </span>
          ))}
        </p>
        <p className="mt-0.5 break-all text-[10px] text-faint">{meta}</p>
      </div>
    </div>
  );
}
