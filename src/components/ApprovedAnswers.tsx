"use client";

import { Fragment, useState } from "react";
import { Archive, ChevronDown, ChevronRight, Loader2, MessageSquareText, Pencil, X } from "lucide-react";
import { ROLE_RANK, callApi, formatTime, questionKey, type ApprovedAnswerView, type LiveChunk, type Role, type Session, type Snapshot, type Ticket } from "@/lib/mock-store";
import { Badge, Button, Modal, inputCls, roleTone, type BadgeTone } from "./ui-primitives";
import { readableChunk } from "@/lib/plain-text";

export interface Draft {
  ticket?: Ticket;
  old?: ApprovedAnswerView; // the answer to change
}

interface Props {
  session: Session;
  snap: Snapshot | null;
  refresh: () => Promise<void>;
  notify: (text: string, tone?: "ok" | "bad" | "info") => void;
}

/** The question as it was asked; the title of a task cuts it off. */
export const askedIn = (t: Ticket) => /Frage: „([\s\S]*)“$/.exec(t.description)?.[1] ?? "";

/** The answer in force or to be checked that covers the question of this task. */
export const answerTo = (t: Ticket, all: ApprovedAnswerView[] | null | undefined) =>
  all?.find((a) => a.state !== "ended" && a.questions.some((q) => questionKey(q) === questionKey(askedIn(t))));

const STATE: Record<ApprovedAnswerView["state"], { text: string; tone: BadgeTone }> = {
  stale: { text: "Quelle geändert, prüfen", tone: "warn" },
  valid: { text: "gilt", tone: "ok" },
  ended: { text: "beendet", tone: "neutral" },
};
const ORDER = { stale: 0, valid: 1, ended: 2 };

const th = "sticky top-0 z-10 border-b border-line bg-surface px-4 py-2.5 text-left text-[10px] font-semibold uppercase tracking-[0.1em] text-faint";
const td = "border-b border-line px-4 py-2.5 align-top";

export function AnswerList({ session, snap, refresh, notify, onEdit }: Props & { onEdit: (d: Draft) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const [ending, setEnding] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const list = [...(snap?.approvedAnswers ?? [])].reverse().sort((a, b) => ORDER[a.state] - ORDER[b.state]);

  const end = async () => {
    setBusy(true);
    const r = await callApi("end_answer", { id: ending, reason }, session.token);
    setBusy(false);
    if (!r.ok) return notify(r.error, "bad");
    setEnding(null);
    notify(`${ending} wird nicht mehr gezeigt.`, "ok");
    await refresh();
  };

  return (
    <div className="animate-fade-in space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <p className="max-w-2xl text-xs leading-5 text-faint">
          Wer genau eine dieser Fragen stellt, bekommt sofort Ihre Antwort. Ändert sich etwas an einem Quelldokument, wird sie nicht mehr gezeigt, bis Sie sie geprüft haben.
        </p>
        <Button onClick={() => onEdit({})}><MessageSquareText size={14} /> Neue Antwort</Button>
      </div>
      <div className="overflow-x-auto rounded-xl border border-line shadow-card">
        <table className="w-full border-separate border-spacing-0 text-xs">
          <thead><tr><th className={th}>Nummer</th><th className={th}>Frage</th><th className={th}>Lesbar ab</th><th className={th}>Freigegeben</th><th className={th}>Status</th></tr></thead>
          <tbody>
            {!list.length && <tr><td colSpan={5} className="px-4 py-10 text-center text-faint">Noch keine freigegebenen Antworten. Offene Fragen stehen unter „Aufgaben &amp; Audit-Log“.</td></tr>}
            {list.map((a) => (
              <Fragment key={a.id}>
                <tr onClick={() => setOpen(open === a.id ? null : a.id)} className="cursor-pointer hover:bg-raised/40">
                  <td className={`${td} font-mono text-fg`}>
                    <button aria-expanded={open === a.id} className="flex items-center gap-1.5">{open === a.id ? <ChevronDown size={12} className="text-faint" /> : <ChevronRight size={12} className="text-faint" />} {a.id}</button>
                  </td>
                  <td className={`${td} break-words text-fg`}>{a.questions[0]}{a.questions.length > 1 && <span className="text-faint"> (+{a.questions.length - 1})</span>}</td>
                  <td className={td}><Badge tone={roleTone(a.minRole)}>{a.minRole}</Badge></td>
                  <td className={`${td} text-muted`}>{formatTime(a.approvedAt)}<div className="text-faint">{a.approvedBy}</div></td>
                  <td className={td}><Badge tone={STATE[a.state].tone}>{STATE[a.state].text}</Badge></td>
                </tr>
                {open === a.id && (
                  <tr>
                    <td colSpan={5} className="border-b border-line bg-surface px-4 py-3">
                      <div className="max-w-3xl space-y-3 text-[13px] leading-6">
                        {a.questions.length > 1 && <ul className="list-disc pl-5 text-muted">{a.questions.map((q) => <li key={q}>{q}</li>)}</ul>}
                        <p className="whitespace-pre-line break-words text-fg">{a.answer}</p>
                        <p className="text-xs text-faint">Quellen: {a.sources.map((s) => `${s.docName} ${s.section}`).join("; ")}</p>
                        {a.state === "ended" ? (
                          <p className="text-xs text-faint">Beendet am {formatTime(a.endedAt!)} von {a.endedBy}. Der Grund steht im Audit-Log.</p>
                        ) : (
                          <div className="flex flex-wrap gap-2">
                            <Button variant="outline" onClick={() => onEdit({ old: a })}><Pencil size={13} /> {a.state === "stale" ? "Prüfen und neu freigeben" : "Ändern"}</Button>
                            <Button variant="outline" onClick={() => { setReason(""); setEnding(a.id); }}><Archive size={13} /> Beenden …</Button>
                          </div>
                        )}
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      <Modal open={ending !== null} title={`${ending} beenden`} onClose={() => setEnding(null)}
        footer={<>
          <Button variant="ghost" onClick={() => setEnding(null)}>Abbrechen</Button>
          <Button variant="danger" onClick={end} disabled={busy || reason.trim().length < 3}>Beenden</Button>
        </>}>
        <p>Die Antwort wird sofort nicht mehr gezeigt. Die Frage läuft danach wieder durch die normale Suche.</p>
        <label htmlFor="end-reason" className="block text-xs text-faint">Begründung (steht im Audit-Log, lesbar ab L2)</label>
        <textarea id="end-reason" autoFocus value={reason} onChange={(e) => setReason(e.target.value)} rows={2} maxLength={500} className={inputCls} />
      </Modal>
    </div>
  );
}

/** Write, change or renew an answer. Mount it with a key per draft. */
export function AnswerEditor({ draft: { ticket, old }, session, snap, refresh, notify, onClose }: Props & { draft: Draft; onClose: () => void }) {
  const [questions, setQuestions] = useState(() => (old?.questions ?? [ticket ? askedIn(ticket) : ""]).join("\n"));
  const [answer, setAnswer] = useState(old?.answer ?? "");
  const [role, setRole] = useState<Role>(old?.minRole ?? "L1");
  // the sections as they are shown here: the server refuses them if they have changed since
  const [sources, setSources] = useState<LiveChunk[]>(() => (old?.sources ?? []).flatMap((s) => snap?.chunks.find((c) => c.id === s.chunkId) ?? snap?.chunks.find((c) => c.docName === s.docName && c.section === s.section) ?? []));
  const [find, setFind] = useState("");
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const [touched, setTouched] = useState(false);

  const words = find.toLowerCase().split(/\s+/).filter(Boolean);
  const found = words.length ? (snap?.chunks ?? []).filter((c) => !sources.some((s) => s.id === c.id) && words.every((w) => `${c.docName} ${c.section} ${c.content}`.toLowerCase().includes(w))) : [];
  const needed = sources.reduce<Role>((r, c) => (ROLE_RANK[c.minRole] > ROLE_RANK[r] ? c.minRole : r), "L1");
  const minRole = ROLE_RANK[role] < ROLE_RANK[needed] ? needed : role;
  const lines = questions.split("\n").map((q) => q.trim()).filter(Boolean);
  const close = () => { if (!touched || window.confirm("Eingaben verwerfen?")) onClose(); };

  const save = async () => {
    setBusy(true);
    const r = await callApi<{ id: string }>("approve_answer", {
      questions: lines, answer, minRole, sources: sources.map((c) => ({ id: c.id, sha256: c.sha256 })),
      ...(old ? { replaces: old.id } : {}), ...(ticket ? { ticketId: ticket.id, reply: minRole === "L1" ? "" : reply } : {}),
    }, session.token);
    setBusy(false);
    if (!r.ok) {
      notify(r.error, "bad"); // the input stays
      return void refresh();
    }
    notify(`${r.id} ist freigegeben und wird ab sofort gezeigt.`, "ok");
    onClose();
    await refresh();
  };

  return (
    <Modal open wide title={old ? `${old.id} ändern` : "Antwort freigeben"} onClose={close}
      footer={<>
        <Button variant="ghost" onClick={close}>Abbrechen</Button>
        <Button variant="success" onClick={save} disabled={busy || !lines.length || answer.trim().length < 3 || !sources.length || sources.length > 5}>
          {busy && <Loader2 size={14} className="animate-spin" />} Freigeben
        </Button>
      </>}>
      <div className="space-y-4" onChange={() => setTouched(true)}>
        {old?.state === "stale" && <p className="rounded-lg border border-warn/30 bg-warn/5 p-3 text-[13px] leading-5 text-warn-fg">Mindestens ein Quelldokument hat sich geändert. Bitte die Antwort mit dem heutigen Text der Quellen vergleichen. Bisher: {old.sources.map((s) => `${s.docName} ${s.section}`).join("; ")}.</p>}
        <div>
          <label htmlFor="aa-questions" className="block text-xs text-faint">Fragen, eine pro Zeile. Die Antwort erscheint nur bei genau diesem Wortlaut; Großschreibung und das Zeichen am Ende sind egal. Bitte keine Namen oder persönlichen Angaben stehen lassen.</label>
          <textarea id="aa-questions" value={questions} onChange={(e) => setQuestions(e.target.value)} rows={3} className={inputCls} />
        </div>
        <div>
          <label htmlFor="aa-answer" className="block text-xs text-faint">Ihre Antwort</label>
          <textarea id="aa-answer" value={answer} onChange={(e) => setAnswer(e.target.value)} rows={5} maxLength={2000} className={inputCls} />
        </div>
        <div className="space-y-2">
          <label htmlFor="aa-find" className="block text-xs text-faint">Quellen (mindestens eine, höchstens fünf Abschnitte)</label>
          {sources.map((c) => (
            <div key={c.id} data-testid="aa-source" className="rounded-lg border border-line bg-surface px-3 py-2 text-xs">
              <div className="flex items-start gap-2">
                <span className="min-w-0 flex-1 break-words font-medium text-fg">{c.docName} · {c.section}</span>
                <Badge tone={roleTone(c.minRole)}>{c.minRole}</Badge>
                <button aria-label={`${c.docName} ${c.section} entfernen`} className="text-faint hover:text-fg" onClick={() => { setTouched(true); setSources((s) => s.filter((x) => x !== c)); }}><X size={14} /></button>
              </div>
              <p className="mt-1 max-h-32 overflow-y-auto whitespace-pre-line leading-5">{readableChunk(c.content)}</p>
            </div>
          ))}
          <input id="aa-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Wörter aus Dokument oder Abschnitt …" className={inputCls} />
          {words.length > 0 && (
            <ul className="max-h-48 divide-y divide-line overflow-y-auto rounded-lg border border-line text-xs">
              {found.slice(0, 20).map((c) => (
                <li key={c.id}>
                  <button className="w-full px-3 py-2 text-left hover:bg-raised" onClick={() => { setTouched(true); setSources((s) => [...s, c]); setFind(""); }}>
                    <span className="font-medium text-fg">{c.docName} · {c.section}</span> <Badge tone={roleTone(c.minRole)}>{c.minRole}</Badge>
                    <span className="mt-0.5 line-clamp-2 block text-faint">{readableChunk(c.content)}</span>
                  </button>
                </li>
              ))}
              {found.length > 20 && <li className="px-3 py-2 text-faint">{found.length - 20} weitere, bitte genauer suchen.</li>}
              {!found.length && <li className="px-3 py-2 text-faint">Kein weiterer Abschnitt mit diesen Wörtern.</li>}
            </ul>
          )}
        </div>
        <div>
          <label htmlFor="aa-role" className="block text-xs text-faint">Wer darf Frage und Antwort lesen?</label>
          <select id="aa-role" value={minRole} onChange={(e) => setRole(e.target.value as Role)} className={inputCls}>
            {(["L1", "L2", "L3"] as const).filter((r) => ROLE_RANK[r] >= ROLE_RANK[needed]).map((r) => <option key={r} value={r}>{r === "L1" ? "Alle (L1, ohne Anmeldung)" : r === "L2" ? "Ab IT-Administration (L2)" : "Nur CISO (L3)"}</option>)}
          </select>
          {needed !== "L1" && <p className="mt-1 text-xs text-faint">Weniger als {needed} geht nicht: Eine Quelle ist erst ab {needed} lesbar.</p>}
        </div>
        {ticket?.receipts && minRole !== "L1" && (
          <div>
            <label htmlFor="aa-reply" className="block text-xs text-warn-fg">Wer gefragt hat, war nicht angemeldet und sieht diese Antwort nicht. Rückmeldung an die Person (optional, ohne Anmeldung lesbar):</label>
            <textarea id="aa-reply" value={reply} onChange={(e) => setReply(e.target.value)} rows={2} maxLength={500} className={inputCls} />
          </div>
        )}
      </div>
    </Modal>
  );
}
