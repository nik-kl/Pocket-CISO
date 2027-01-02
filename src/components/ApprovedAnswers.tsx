"use client";

import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { ROLE_RANK, callApi, formatTime, questionKey, type ApprovedAnswerView, type FastResult, type LiveChunk, type Role, type Session, type Snapshot, type Ticket } from "@/lib/mock-store";
import { Badge, Button, LinkButton, Modal, Note, READERS, inputCls, sectionLabel, type BadgeTone } from "./ui-primitives";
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
  stale: { text: "Quelle geändert, bitte prüfen", tone: "bad" },
  valid: { text: "Gilt", tone: "ok" },
  ended: { text: "Beendet", tone: "neutral" },
};

/** Ends an answer after a reason. `id` null: closed. */
function EndAnswer({ id, session, refresh, notify, onClose }: Props & { id: string | null; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const close = () => { setReason(""); onClose(); };

  const end = async () => {
    setBusy(true);
    const r = await callApi("end_answer", { id, reason }, session.token);
    setBusy(false);
    if (!r.ok) return notify(r.error, "bad");
    close();
    notify(`${id} wird nicht mehr gezeigt.`, "ok");
    await refresh();
  };

  return (
    <Modal open={id !== null} title="Antwort beenden" onClose={close}
      footer={<>
        <Button variant="outline" onClick={close}>Abbrechen</Button>
        <Button variant="danger" onClick={end} disabled={busy || reason.trim().length < 3}>Beenden</Button>
      </>}>
      <p>Die Antwort wird sofort nicht mehr gezeigt. Die Frage läuft danach wieder durch die normale Suche.</p>
      <label htmlFor="end-reason" className="block font-semibold">Begründung</label>
      <textarea id="end-reason" autoFocus value={reason} onChange={(e) => setReason(e.target.value)} rows={2} maxLength={500} className={inputCls} />
      <p className="text-base text-muted">Steht danach im Protokoll. IT und CISO können sie lesen.</p>
    </Modal>
  );
}

export interface Touched { answer: ApprovedAnswerView; sections: { section: string; content: string }[] }

/** Approved answers a document may contradict, each beside the sections that say so. */
export function TouchedAnswers({ items, ...props }: Props & { items: Touched[] }) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [ending, setEnding] = useState<string | null>(null);
  return (
    <>
      <ul className="grid gap-3">
        {items.map(({ answer: a, sections }) => (
          <li key={a.id} data-testid="touched" className="rounded-lg border border-line bg-canvas px-4 py-3 [overflow-wrap:anywhere]">
            <h4 className="font-semibold">{a.questions[0]}</h4>
            <p className="mt-1 whitespace-pre-line">{a.answer}</p>
            {sections.length > 0 && (
              <details className="mt-1">
                <summary className="min-h-11 py-2 text-base font-semibold text-brand">Im neuen Dokument: {sectionLabel(sections[0].section)}{sections.length > 1 && ` und ${sections.length - 1} weitere`}</summary>
                {sections.map((s, i) => <p key={i} className="mb-2 whitespace-pre-line font-serif"><span className="font-sans font-semibold">{sectionLabel(s.section)}</span><br />{readableChunk(s.content)}</p>)}
              </details>
            )}
            <div className="flex flex-wrap items-center gap-x-6">
              <LinkButton onClick={() => setDraft({ old: a })}>Ändern</LinkButton>
              <LinkButton onClick={() => setEnding(a.id)}>Beenden</LinkButton>
            </div>
          </li>
        ))}
      </ul>
      {draft && <AnswerEditor key={draft.old!.id} draft={draft} {...props} onClose={() => setDraft(null)} />}
      <EndAnswer id={ending} {...props} onClose={() => setEnding(null)} />
    </>
  );
}

const ORDER = { stale: 0, valid: 1, ended: 2 };

export function AnswerList({ session, snap, refresh, notify, onEdit }: Props & { onEdit: (d: Draft) => void }) {
  const [ending, setEnding] = useState<string | null>(null);
  const list = [...(snap?.approvedAnswers ?? [])].reverse().sort((a, b) => ORDER[a.state] - ORDER[b.state]);

  return (
    <div className="max-w-4xl">
      <p className="text-muted">Diese Antworten hat der CISO selbst geschrieben. Wer genau eine dieser Fragen stellt, bekommt sie statt einer KI-Antwort. Ändert sich ein Quelldokument, wird sie nicht mehr gezeigt, bis sie geprüft ist.</p>
      <Button variant="outline" className="mt-4" onClick={() => onEdit({})}>Neue Antwort schreiben</Button>
      {!list.length && <p className="mt-6">Noch keine freigegebenen Antworten. Offene Fragen stehen unter Aufgaben.</p>}
      <ul className="mt-5 grid gap-3">
        {list.map((a) => (
          <li key={a.id} className="rounded-lg border border-line bg-canvas px-5 py-4 [overflow-wrap:anywhere]">
            <Badge tone={STATE[a.state].tone}>{STATE[a.state].text}</Badge>
            <h2 className="mt-2 font-semibold">{a.questions[0]}</h2>
            {a.questions.length > 1 && <p className="text-base text-muted">Auch bei: {a.questions.slice(1).join(" / ")}</p>}
            <p className="mt-1.5 whitespace-pre-line">{a.answer}</p>
            <p className="mt-2 text-base text-muted">
              Lesen: {READERS[a.minRole]}. Quelle: {a.sources.map((s) => `${s.docName}, ${sectionLabel(s.section)}`).join("; ")}.<br />
              {a.state === "ended" ? `Beendet am ${formatTime(a.endedAt!)} von ${a.endedBy}. Der Grund steht im Protokoll.` : `Freigegeben am ${formatTime(a.approvedAt)} von ${a.approvedBy}.`}
            </p>
            {a.state !== "ended" && (
              <div className="mt-2 flex flex-wrap items-center gap-x-6 gap-y-1">
                {a.state === "stale" ? <Button onClick={() => onEdit({ old: a })}>Prüfen und neu freigeben</Button> : <LinkButton onClick={() => onEdit({ old: a })}>Ändern</LinkButton>}
                <LinkButton onClick={() => setEnding(a.id)}>Beenden</LinkButton>
              </div>
            )}
          </li>
        ))}
      </ul>
      <EndAnswer id={ending} session={session} snap={snap} refresh={refresh} notify={notify} onClose={() => setEnding(null)} />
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

  // what the search finds for an open question: a starting point for the CISO, who picks the source and releases the text
  const [hints, setHints] = useState<string[]>([]);
  const asked = ticket && !old ? askedIn(ticket) : "";
  useEffect(() => {
    if (!asked) return;
    let off = false;
    void callApi<{ fast: FastResult | null }>("query_fast", { question: asked }, session.token).then((r) => {
      if (!off && r.ok) setHints((r.fast?.passages ?? []).flatMap((p) => p.shown.slice(0, 1)));
    });
    return () => { off = true; };
  }, [asked, session.token]);

  const words = find.toLowerCase().split(/\s+/).filter(Boolean);
  const found = words.length ? (snap?.chunks ?? []).filter((c) => !sources.some((s) => s.id === c.id) && words.every((w) => `${c.docName} ${c.section} ${c.content}`.toLowerCase().includes(w))) : [];
  const listed = words.length ? found.slice(0, 20) : hints.flatMap((id) => snap?.chunks.find((c) => c.id === id && !sources.some((s) => s.id === id)) ?? []);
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
    <Modal open wide title={old ? "Antwort ändern" : "Antwort freigeben"} onClose={close}
      footer={<>
        <Button variant="outline" onClick={close}>Abbrechen</Button>
        <Button onClick={save} disabled={busy || !lines.length || answer.trim().length < 3 || !sources.length || sources.length > 5}>
          Freigeben
        </Button>
      </>}>
      <div className="space-y-5" onChange={() => setTouched(true)}>
        {old?.state === "stale" && <Note tone="bad">Mindestens ein Quelldokument hat sich geändert. Bitte die Antwort mit dem heutigen Text der Quellen vergleichen. Bisher: {old.sources.map((s) => `${s.docName} ${s.section}`).join("; ")}.</Note>}
        <div>
          <label htmlFor="aa-questions" className="mb-1.5 block font-semibold">Fragen, eine pro Zeile</label>
          <textarea id="aa-questions" value={questions} onChange={(e) => setQuestions(e.target.value)} rows={3} className={inputCls} />
          <p className="mt-1.5 text-base text-muted">Die Antwort erscheint nur bei genau diesem Wortlaut. Bitte keine Namen oder persönlichen Angaben stehen lassen.</p>
        </div>
        <div className="space-y-2">
          <label htmlFor="aa-find" className="mb-1.5 block font-semibold">Quellen, ein bis fünf Abschnitte</label>
          {sources.map((c) => (
            <div key={c.id} data-testid="aa-source" className="rounded-lg bg-raised py-2 pl-4 pr-1.5">
              <div className="flex items-start gap-2">
                <span className="min-w-0 flex-1 pt-2 font-semibold [overflow-wrap:anywhere]">{c.docName}, {sectionLabel(c.section)} <span className="font-normal text-muted">(Lesen: {READERS[c.minRole]})</span></span>
                <button aria-label={`${c.docName} ${c.section} entfernen`} className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-canvas" onClick={() => { setTouched(true); setSources((s) => s.filter((x) => x !== c)); }}><X size={20} aria-hidden /></button>
              </div>
              <p className="max-h-36 overflow-y-auto whitespace-pre-line pr-3 font-serif">{readableChunk(c.content)}</p>
              {!answer.trim() && readableChunk(c.content).length <= 2000 && <LinkButton onClick={() => { setTouched(true); setAnswer(readableChunk(c.content)); }}>Text als Antwort übernehmen</LinkButton>}
            </div>
          ))}
          <input id="aa-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Dokument oder Wörter daraus suchen" className={inputCls} />
          {!words.length && listed.length > 0 && <p className="text-base text-muted">Vorschläge der Suche zu dieser Frage, nicht geprüft:</p>}
          {(words.length > 0 || listed.length > 0) && (
            <ul className="max-h-64 divide-y divide-line overflow-y-auto rounded-lg border border-line">
              {listed.map((c) => (
                <li key={c.id}>
                  <button className="w-full px-4 py-2.5 text-left [overflow-wrap:anywhere] hover:bg-raised" onClick={() => { setTouched(true); setSources((s) => [...s, c]); setFind(""); }}>
                    <span className="font-semibold">{c.docName}, {sectionLabel(c.section)} <span className="font-normal text-muted">(Lesen: {READERS[c.minRole]})</span></span>
                    <span className="line-clamp-2 text-base text-muted">{readableChunk(c.content)}</span>
                  </button>
                </li>
              ))}
              {found.length > 20 && <li className="px-4 py-2.5 text-muted">{found.length - 20} weitere, bitte genauer suchen.</li>}
              {!listed.length && <li className="px-4 py-2.5 text-muted">Kein weiterer Abschnitt mit diesen Wörtern.</li>}
            </ul>
          )}
        </div>
        <div>
          <label htmlFor="aa-answer" className="mb-1.5 block font-semibold">Ihre Antwort</label>
          <textarea id="aa-answer" value={answer} onChange={(e) => setAnswer(e.target.value)} rows={5} maxLength={2000} className={inputCls} />
        </div>
        <div>
          <label htmlFor="aa-role" className="mb-1.5 block font-semibold">Wer darf Frage und Antwort lesen?</label>
          <select id="aa-role" value={minRole} onChange={(e) => setRole(e.target.value as Role)} className={inputCls}>
            {(["L1", "L2", "L3"] as const).filter((r) => ROLE_RANK[r] >= ROLE_RANK[needed]).map((r) => <option key={r} value={r}>{READERS[r]}</option>)}
          </select>
          {needed !== "L1" && <p className="mt-1.5 text-base text-muted">Mehr Personen geht nicht. Lesen dürfen eine der Quellen: {READERS[needed]}.</p>}
        </div>
        {ticket?.receipts && minRole !== "L1" && (
          <div>
            <label htmlFor="aa-reply" className="mb-1.5 block font-semibold">Rückmeldung an die fragende Person (optional)</label>
            <p className="mb-1.5 text-base text-muted">Wer gefragt hat, war nicht angemeldet und sieht diese Antwort nicht. Die Rückmeldung ist ohne Anmeldung lesbar.</p>
            <textarea id="aa-reply" value={reply} onChange={(e) => setReply(e.target.value)} rows={2} maxLength={500} className={inputCls} />
          </div>
        )}
      </div>
    </Modal>
  );
}
