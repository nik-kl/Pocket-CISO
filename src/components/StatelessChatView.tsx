"use client";

import { Fragment, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import {
  QUICK_ACTIONS, ROLE_META, ROLE_RANK, callApi, citationLabel, formatTime,
  type FastHit, type Passage, type FastResult, type LiveChunk, type QueryResult, type Role, type Session, type Snapshot, type Ticket, type TicketReply,
} from "@/lib/mock-store";
import { BackButton, Badge, Button, Folder, LinkButton, Note, READERS, inputCls, sectionLabel, type BadgeTone } from "./ui-primitives";
import { plainText, readableChunk } from "@/lib/plain-text";

interface Props {
  session: Session;
  snap: Snapshot | null;
  notify: (text: string, tone?: "ok" | "bad" | "info") => void;
  onElevate: (role: Role) => void;
  onOpenDoc: (doc: string) => void;
  active: boolean; // on screen: a hidden question is not asked again
}

// Pipeline B UI: every submit is an isolated query — only the question (never history) is sent to /api/v1.
// Two stages: query_fast shows verbatim source sentences with the key sentence highlighted (no LLM), then query confirms an
// answer or not; after CHECK_TIMEOUT_MS without stage 2 the status reads "Prüfung läuft noch".
const CHECK_TIMEOUT_MS = 8000;

export default function StatelessChatView({ session, snap, notify, onElevate, onOpenDoc, active }: Props) {
  const [input, setInput] = useState("");
  const [submitted, setSubmitted] = useState<{ text: string; nonce: number } | null>(null);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [fast, setFast] = useState<FastResult | null | undefined>(undefined); // undefined = stage 1 pending, null = none
  const [timedOut, setTimedOut] = useState(false);
  const [loading, setLoading] = useState(false);
  const [openChunkId, setOpenChunkId] = useState<string | null>(null);
  const [ticket, setTicket] = useState<{ nonce: number; data: Ticket; receipt?: string } | null>(null);
  const [ticketBusy, setTicketBusy] = useState(false);
  const asked = useRef("");

  // Re-runs when the question, the identity or the live DB version changes (e.g. after a CISO merge).
  useEffect(() => {
    const run = JSON.stringify([submitted, session.token, snap?.liveVersion]);
    if (!submitted || !active || asked.current === run) return;
    asked.current = run;
    let off = false;
    let done = false;
    setLoading(true);
    setFast(undefined);
    setResult(null);
    setTimedOut(false);
    const timer = setTimeout(() => !off && setTimedOut(true), CHECK_TIMEOUT_MS);
    (async () => {
      const f = await callApi<{ fast: FastResult | null }>("query_fast", { question: submitted.text }, session.token);
      if (off) return;
      setFast(f.ok ? f.fast : null);
      const r = await callApi<{ result: QueryResult }>("query", { question: submitted.text }, session.token);
      if (off) return;
      done = true;
      clearTimeout(timer);
      setLoading(false);
      if (r.ok) setResult(r.result);
      else notify(r.error, "bad");
    })();
    return () => {
      off = true;
      clearTimeout(timer);
      if (!done) asked.current = ""; // left before the answer: ask again on return
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [submitted, session.token, snap?.liveVersion, active]);

  const ask = (text: string) => {
    if (text.trim().length < 3) return;
    setInput("");
    setTicket(null); // belongs to the question before
    setResult(null);
    setFast(undefined);
    setLoading(true);
    asked.current = "";
    setSubmitted((prev) => ({ text: text.trim(), nonce: (prev?.nonce ?? 0) + 1 }));
    setOpenChunkId(null);
  };

  const createTicket = async () => {
    if (!submitted) return;
    setTicketBusy(true);
    const wrong = result && (result.kind === "answer" || result.trace.contradiction);
    const sources = result?.segments.flatMap((x) => (x.type === "cite" ? [x.chunkId] : []));
    const r = await callApi<{ ticket: Ticket; receipt?: string }>("create_ticket", { question: submitted.text, reason: result?.kind === "denied" ? "RBAC" : wrong ? "WRONG_ANSWER" : "LOW_CONFIDENCE", ...(wrong ? { sources } : {}) }, session.token);
    setTicketBusy(false);
    if (r.ok) {
      setTicket({ nonce: submitted.nonce, data: r.ticket, receipt: r.receipt });
      if (r.receipt) saveReceipts([...receipts(), r.receipt]);
      notify(`${wrong ? "Antwort" : "Frage"} als ${r.ticket.id} an das CISO-Office gemeldet.`, "ok");
    } else notify(r.error, "bad");
  };

  const activeTicket = ticket && submitted && ticket.nonce === submitted.nonce ? ticket : null;

  return (
    <div>
      {submitted && <BackButton onClick={() => { setSubmitted(null); setOpenChunkId(null); }}>Zurück zum Anfang</BackButton>}
      {!submitted && <h1 className="mb-6 text-[28px] font-semibold leading-tight tracking-tight md:text-[34px]">Was sagt unsere Richtlinie dazu?</h1>}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          ask(input);
        }}
        className="max-w-3xl"
      >
        <label htmlFor="question" className="mb-2 block font-semibold">{submitted ? "Neue Frage" : "Ihre Frage"}</label>
        <div className="flex gap-2.5">
          <input
            id="question"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              // WebKit: while suggestions are shown, Enter only closes them. A normal submit has emptied the field by then, a picked suggestion has changed it.
              const field = e.currentTarget, typed = field.value;
              if (e.key === "Enter" && typed && !e.nativeEvent.isComposing) setTimeout(() => field.value === typed && field.form?.requestSubmit(), 150);
            }}
            placeholder="Frage eingeben"
            autoComplete="off"
            maxLength={500}
            list="answered-questions"
            className={inputCls}
          />
          <datalist id="answered-questions">{snap?.answeredQuestions.map((q) => <option key={q} value={q} />)}</datalist>
          <Button type="submit" disabled={input.trim().length < 3} className="shrink-0">Fragen</Button>
        </div>
      </form>

      {!submitted ? (
        <Start role={session.role} snap={snap} active={active} onPick={ask} />
      ) : (
        <ResultView
          key={submitted.nonce}
          result={result}
          fast={fast}
          timedOut={timedOut}
          question={submitted.text}
          role={session.role}
          loading={loading}
          openChunkId={openChunkId}
          onCite={setOpenChunkId}
          onOpenDoc={onOpenDoc}
          ticket={activeTicket}
          ticketBusy={ticketBusy}
          onCreateTicket={createTicket}
          onElevate={onElevate}
        />
      )}
      <p className="mt-12 text-[15px] text-muted">
        Hier antwortet eine KI aus freigegebenen Dokumenten, sie kann sich irren. Jede Frage steht für sich, frühere Fragen fließen nicht ein.
      </p>
    </div>
  );
}

// Receipts of own questions, in this browser only: L1 has no login, so nothing else ties a question to a person.
const RECEIPTS_KEY = "pocket-ciso-receipts";
function receipts(): string[] {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(RECEIPTS_KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}
function saveReceipts(all: string[]) {
  try {
    localStorage.setItem(RECEIPTS_KEY, JSON.stringify([...new Set(all)].slice(-20)));
  } catch {} // blocked storage: the question is reported anyway, only the reply does not show here
}

function Remembered({ receipt }: { receipt: string }) {
  const [kept, setKept] = useState(() => receipts().includes(receipt));
  if (!kept) return null;
  return (
    <div className="text-base text-muted">
      <p>Was daraus wird, steht in diesem Browser unter „Fragen“ am Anfang der Seite.</p>
      <LinkButton onClick={() => { saveReceipts(receipts().filter((r) => r !== receipt)); setKept(false); }}>Gemeinsam genutztes Gerät? Nicht merken</LinkButton>
    </div>
  );
}

function MyQuestions({ onPick, active }: { onPick: (q: string) => void; active: boolean }) {
  const [list, setList] = useState<TicketReply[]>([]);
  useEffect(() => {
    const mine = receipts();
    if (!active || !mine.length) return;
    let off = false;
    void callApi<{ replies: TicketReply[] }>("ticket_replies", { receipts: mine }).then((r) => !off && r.ok && setList(r.replies.reverse()));
    return () => { off = true; };
  }, [active]);
  if (!list.length) return null;
  return (
    <section aria-label="Ihre Meldungen" className="mt-9 max-w-3xl">
      <h2 className="mb-2 text-lg font-semibold">Ihre Meldungen an das CISO-Office</h2>
      <ul className="divide-y divide-line rounded-lg border border-line bg-canvas">
        {list.map((t) => (
          <li key={t.id} className="flex items-start gap-3 py-3 pl-4 pr-1.5">
            <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
              <Badge tone={t.status === "resolved" ? "ok" : "neutral"}>{t.status === "resolved" ? "Erledigt" : "Offen"}</Badge>
              <p className="mt-1.5 font-semibold">{t.title}</p>
              {t.reply && <p className="mt-1 whitespace-pre-line">{t.reply}</p>}
              {t.ask && <LinkButton onClick={() => onPick(t.ask!)}>Antwort des CISO-Office ansehen</LinkButton>}
            </div>
            <button aria-label={`${t.id} hier nicht mehr anzeigen`} title="Hier nicht mehr anzeigen" className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-raised"
              onClick={() => { saveReceipts(receipts().filter((r) => !t.receipts.includes(r))); setList((l) => l.filter((x) => x !== t)); }}><X size={20} aria-hidden /></button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Start({ role, snap, active, onPick }: { role: Role; snap: Snapshot | null; active: boolean; onPick: (q: string) => void }) {
  const docs = new Set(snap?.chunks.map((c) => c.docName)).size;
  return (
    <>
      <p className="mt-6 max-w-3xl">
        Sie bekommen eine Antwort und daneben die Stelle im Original. Steht nichts dazu in den Dokumenten, sagt das System das, und Sie können die Frage an das CISO-Office weitergeben.
      </p>
      {snap && (
        <p className="mt-2 max-w-3xl text-muted">
          {docs ? `${docs === 1 ? "1 Dokument ist" : `${docs} Dokumente sind`} für Sie freigegeben.` : "Für Sie ist noch kein Dokument freigegeben. Bis dahin kann das System nichts beantworten."}
        </p>
      )}
      <MyQuestions onPick={onPick} active={active} />
      {snap?.demo && (
        <section className="mt-9 max-w-3xl">
          <h2 className="mb-2 text-lg font-semibold">Beispiele</h2>
          <ul className="divide-y divide-line rounded-lg border border-line bg-canvas">
            {QUICK_ACTIONS.map((q) => {
              const hint = q.fallback ? "Steht in keinem Dokument" : ROLE_RANK[role] < ROLE_RANK[q.minRole] ? `Nur mit Anmeldung (${READERS[q.minRole]})` : "";
              return (
                <li key={q.input}>
                  <button onClick={() => onPick(q.input)} className="min-h-14 w-full px-4 py-3 text-left hover:bg-raised">
                    <span className="font-semibold">{q.input}</span>
                    {hint && <span className="block text-base text-muted">{hint}</span>}
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}
    </>
  );
}

interface ResultProps {
  result: QueryResult | null;
  fast: FastResult | null | undefined;
  timedOut: boolean;
  question: string;
  role: Role;
  loading: boolean;
  openChunkId: string | null;
  onCite: (id: string) => void;
  onOpenDoc: (doc: string) => void;
  ticket: { data: Ticket; receipt?: string } | null;
  ticketBusy: boolean;
  onCreateTicket: () => void;
  onElevate: (r: Role) => void;
}

type Status = "approved" | "checking" | "slow" | "failed" | "confirmed" | "unconfirmed" | "overloaded";

const STATUS: Record<Status, { label: string; tone: BadgeTone }> = {
  checking: { label: "Antwort wird geprüft …", tone: "neutral" },
  approved: { label: "Vom CISO freigegeben", tone: "ok" },
  confirmed: { label: "Originaltext, von der KI ausgewählt und geprüft", tone: "neutral" },
  unconfirmed: { label: "Keine Antwort gefunden", tone: "warn" },
  slow: { label: "Prüfung läuft noch …", tone: "neutral" }, // may wait for the model behind others
  failed: { label: "Prüfung fehlgeschlagen", tone: "bad" },
  overloaded: { label: "System ausgelastet", tone: "warn" },
};

function ResultView(p: ResultProps) {
  const { result, fast, role } = p;
  const details = ROLE_RANK[role] >= ROLE_RANK.L2; // L1 sees the simple card only
  const status: Status = result ? (result.approved ? "approved" : result.kind === "answer" ? "confirmed" : result.trace.overloaded ? "overloaded" : "unconfirmed") : !p.loading ? "failed" : p.timedOut ? "slow" : "checking";
  const waiting = status === "checking" || status === "slow";
  const st = STATUS[status];
  const citations: Record<string, LiveChunk> = { ...(fast?.citations ?? {}), ...(result?.citations ?? {}) };
  // stage-1 hits stay on screen; without stage 1 (local engine) the stage-2 search hits are shown the same way, without a key sentence
  const hits: FastHit[] = fast?.hits.length
    ? fast.hits
    : (result?.hits ?? []).map((h) => ({ ...h, sentences: [h.content], key: -1, keySentence: "", source: "ranked" as const, coverage: 0, dense: null }));
  const answer = result && (result.kind === "answer" || result.trace.contradiction);
  const cited = [...new Set(result?.segments.flatMap((x) => (x.type === "cite" ? [x.chunkId] : [])))].filter((id) => citations[id]);
  // everything there is to read: the sources of the answer first, then the other passages found
  const sources = [
    ...cited.map((id) => ({ chunkId: id, docName: citations[id].docName, section: citations[id].section, hit: hits.find((h) => h.chunkId === id) })),
    ...hits.filter((h) => !cited.includes(h.chunkId)).map((h) => ({ chunkId: h.chunkId, docName: h.docName, section: h.section, hit: h })),
  ];
  const source = sources.find((x) => x.chunkId === p.openChunkId) ?? sources[0];
  // up to three sections word for word, whatever the reply; without an answer they stand in place of the single hit
  const passages = (fast?.passages?.length ? fast.passages : result?.passages ?? []).filter((x) => !(answer && x.shown.every((id) => cited.includes(id)))); // search hits are cited too
  const showSource = source && (answer || !passages.length);
  const others = sources.filter((x) => x !== source);
  const behind = [...new Set(others.map((x) => x.docName))].filter((n) => n !== source?.docName).slice(0, 2);

  if (result?.kind === "denied")
    return (
      <section className="mt-10 max-w-3xl">
        <h1 className={questionCls}>{p.question}</h1>
        <Badge tone="warn" className="mt-4">Nicht für alle freigegeben</Badge>
        <p className="mt-3.5 text-xl leading-relaxed">Diese Auskunft ist {result.requiredRole === "L3" ? "nur für den CISO" : "nur für IT und CISO"} bestimmt.</p>
        <p className="mt-2 text-muted">Der Versuch wurde im Protokoll festgehalten.</p>
        <div className="mt-5 flex flex-wrap items-start gap-2.5">
          {result.requiredRole && <Button onClick={() => p.onElevate(result.requiredRole!)}>Als {ROLE_META[result.requiredRole].label} anmelden</Button>}
          <TicketControl {...p} label="Beim CISO-Office anfragen" />
        </div>
      </section>
    );

  const fallback = result?.segments[0]?.type === "text" ? result.segments[0].text : "";
  return (
    <div className="mt-10 grid gap-x-16 gap-y-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.12fr)]">
      <section data-testid="answer-card" data-status={status} className="min-w-0">
        <h1 className={questionCls}>{p.question}</h1>
        <div role="status"><Badge tone={st.tone} className="mt-4">{st.label}</Badge></div>

        {answer ? (
          <p data-testid="confirmed-answer" className="mt-3.5 text-xl leading-relaxed [overflow-wrap:anywhere]">
            {result.segments.map((s, i) =>
              s.type === "text" ? (
                <span key={i} className={result.approved ? "whitespace-pre-line" : undefined}>{result.approved ? s.text : plainText(s.text)}</span>
              ) : s.type === "note" ? (
                <span key={i} className="block pt-2 text-[17px] text-muted">{s.text}</span>
              ) : cited.length > 1 && cited.includes(s.chunkId) && (
                <button key={i} onClick={() => p.onCite(s.chunkId)} aria-label={`Quelle ${cited.indexOf(s.chunkId) + 1}: ${citationLabel(citations[s.chunkId])}`} title={citationLabel(citations[s.chunkId])}
                  className={`mx-1 min-w-7 rounded-md px-2 text-[15px] font-semibold leading-7 ${source?.chunkId === s.chunkId ? "bg-brand text-on-brand" : "bg-raised text-fg"}`}>
                  {cited.indexOf(s.chunkId) + 1}
                </button>
              )
            )}
          </p>
        ) : (
          <p className="mt-3.5 text-xl leading-relaxed">
            {waiting ? (passages.length ? "Diese Stellen könnten zu Ihrer Frage passen. Die Prüfung läuft noch." : hits.length ? "Diese Stelle passt zu Ihrer Frage. Die Antwort folgt gleich." : fast === undefined ? "Passende Stellen werden gesucht." : "Noch keine passende Stelle gefunden. Die Prüfung läuft.")
              : status === "overloaded" ? "Gerade laufen zu viele Anfragen, deshalb wurde keine Antwort geprüft. Bitte in einer Minute noch einmal fragen."
              : status === "failed" ? "Es liegt kein Ergebnis vor. Bitte noch einmal fragen."
              : passages.length ? "Es gibt keine bestätigte Antwort. Daneben stehen Stellen im Wortlaut der Dokumente. Niemand hat geprüft, ob sie zur Frage passen."
              : hits.length ? "Das System konnte keine Antwort bestätigen. Im Original stehen Stellen, die zur Frage passen könnten."
              : fallback || "In den freigegebenen Dokumenten steht nichts dazu."}
          </p>
        )}

        {status === "confirmed" && <p className="mt-3 text-muted">Von einer KI zusammengestellt, nicht von einem Menschen geprüft. Vor wichtigen Entscheidungen bitte das Original lesen.</p>}
        {result?.approved && <p className="mt-3 text-muted">{result.approved.by ? `Von ${result.approved.by}` : "Vom CISO-Office"} geschrieben, nicht von der KI. Freigegeben am {formatTime(result.approved.at)}. Gilt, solange sich die Quelle nicht ändert.</p>}

        {(answer || status === "unconfirmed" || status === "failed") && (
          <div className="mt-4"><TicketControl {...p} label={answer ? "Antwort stimmt nicht? Melden" : "Frage an das CISO-Office weitergeben"} link={!!answer} /></div>
        )}
      </section>

      {(showSource || passages.length > 0) && (
      <div className="min-w-0 space-y-8">
      {showSource && (
        <section aria-label="Originalstelle" className="min-w-0">
          <h2 className="mb-2.5 font-semibold text-muted">Das steht im Original</h2>
          <Folder testId="hit" name={source.docName} behind={behind} onOpen={(n) => p.onCite(others.find((x) => x.docName === n)!.chunkId)}>
            <h3 className="text-xl font-semibold leading-snug tracking-tight">{sectionLabel(source.section)}</h3>
            <Original chunk={citations[source.chunkId]} hit={source.hit} />
            <div className="mt-5 flex flex-wrap items-center justify-between gap-x-5 border-t border-line pt-2 text-base text-muted">
              {citations[source.chunkId] && <span>In Kraft seit {formatTime(citations[source.chunkId].updatedAt).split(",")[0]}</span>}
              <LinkButton onClick={() => p.onOpenDoc(source.docName)}>Ganzes Dokument</LinkButton>
            </div>
          </Folder>
          {others.length > 0 && (
            <div className="mt-6">
              <h2 className="font-semibold text-muted">Weitere Stellen</h2>
              <ul>
                {others.map((x) => <li key={x.chunkId}><LinkButton onClick={() => p.onCite(x.chunkId)} className="[overflow-wrap:anywhere]">{x.docName}, {sectionLabel(x.section)}</LinkButton></li>)}
              </ul>
            </div>
          )}
        </section>
      )}
      {passages.length > 0 && (
        <section aria-label="Stellen im Wortlaut, nicht bestätigt" data-testid="passages" className="min-w-0">
          <h2 className="font-semibold text-muted">{answer ? "Weitere Stellen im Wortlaut" : "Stellen im Wortlaut"}</h2>
          <p className="mb-2.5 text-muted">Nicht bestätigt. Niemand hat geprüft, ob diese Stellen zur Frage passen.</p>
          <div className="space-y-6">
            {passages.map((x) => <PassageView key={x.chunks[0].id} passage={x} hits={hits} onOpenDoc={p.onOpenDoc} />)}
          </div>
        </section>
      )}
      </div>
      )}

      {details && !result?.approved && <div className="min-w-0 lg:col-span-2"><Details {...p} chunk={source && citations[source.chunkId]} hit={source?.hit} /></div>}
    </div>
  );
}

const questionCls = "text-[26px] font-semibold leading-tight tracking-tight [overflow-wrap:anywhere] md:text-[32px]";

/** A section found: its best piece, and on request all of it in the order of the document. */
function PassageView({ passage, hits, onOpenDoc }: { passage: Passage; hits: FastHit[]; onOpenDoc: (name: string) => void }) {
  const [open, setOpen] = useState(false);
  const pieces = passage.chunks.filter((c) => open || passage.shown.includes(c.id));
  return (
    <Folder testId="passage" name={passage.docName}>
      <h3 className="text-xl font-semibold leading-snug tracking-tight">{sectionLabel(passage.section)}</h3>
      {pieces.map((c, n) => (
        <Fragment key={c.id}>
          {n > 0 && passage.chunks.indexOf(c) - passage.chunks.indexOf(pieces[n - 1]) > 1 && <p className="mt-3 text-muted" aria-label="Hier ist Text ausgelassen">[…]</p>}
          <Original chunk={c} hit={hits.find((h) => h.chunkId === c.id)} />
        </Fragment>
      ))}
      <div className="mt-5 flex flex-wrap items-center justify-between gap-x-5 border-t border-line pt-2 text-base text-muted">
        {passage.chunks.length > passage.shown.length
          ? <LinkButton aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Nur die Stelle zeigen" : "Ganzen Abschnitt zeigen"}</LinkButton>
          : <span>In Kraft seit {formatTime(passage.chunks[0].updatedAt).split(",")[0]}</span>}
        <LinkButton onClick={() => onOpenDoc(passage.docName)}>Ganzes Dokument</LinkButton>
      </div>
    </Folder>
  );
}

/** The whole section with its key sentence marked; if the sentence is not found in it word for word, the passage of the search. */
function Original({ chunk, hit }: { chunk?: LiveChunk; hit?: FastHit }) {
  const text = chunk ? readableChunk(chunk.content) : "";
  const key = hit && hit.key >= 0 ? plainText(hit.sentences[hit.key]).trim() : "";
  const at = key ? text.indexOf(key) : -1;
  const parts = at >= 0 ? [text.slice(0, at), key, text.slice(at + key.length)]
    : hit && (key || !text) ? [hit.sentences.slice(0, Math.max(hit.key, 0)).map((t) => `${plainText(t)} `).join(""), key, hit.sentences.slice(hit.key + 1).map((t) => ` ${plainText(t)}`).join("")]
    : [text, "", ""];
  return (
    <p className="mt-3 whitespace-pre-line font-serif text-lg leading-relaxed [overflow-wrap:anywhere]">
      {parts[0]}{parts[1] && <mark data-testid="key-sentence" className="box-decoration-clone bg-mark py-0.5 text-on-mark">{parts[1]}</mark>}{parts[2]}
    </p>
  );
}

/** L2/L3: telemetry of both stages: scores, judge verdict per part, span verifier per sentence. Collapsed by default. */
function Details({ result, fast, role, chunk, hit }: ResultProps & { chunk?: LiveChunk; hit?: FastHit }) {
  const tr = result?.trace;
  const lat = tr?.latencyMs;
  const verdict = (v: unknown) => (v === true ? "ja" : v === false ? "nein" : "keins");
  const score = chunk && (result?.scores?.[chunk.id] ?? hit?.dense);
  const rows: [string, string][] = [
    ...(chunk ? [
      ["Gezeigte Stelle", `Kennung ${chunk.id}\nFreigegeben von ${chunk.approvedBy ?? "CISO-Office"}, ${formatTime(chunk.updatedAt)}\nSHA-256 ${chunk.sha256}${score != null ? `\nÜbereinstimmung ${score.toFixed(3)} (${tr?.engineMode?.startsWith("Local") ? "Anteil der Suchwörter" : "Kosinus-Ähnlichkeit"})` : ""}`],
    ] as [string, string][] : []),
    ...(tr ? [
      ["Suche", `Als ${ROLE_META[role].label}: ${tr.searched} von ${tr.total} Abschnitten durchsucht\nSuchwert ${(tr.retrievalScore ?? tr.confidence).toFixed(2)}`],
      ["Prüfung der Antwort", `${grounding(result.kind, tr)}${(tr.sentences ?? []).map((x) => `\n${x.verified ? "Belegt" : "Nicht belegt"} (${x.source}${x.problems.length ? `, ${x.problems.join(", ")}` : ""}): ${x.text}`).join("")}`],
      ["Urteil je Teilfrage", (tr.parts ?? []).map((x) => `${verdict(x.features?.judge)}, Wortabdeckung ${x.coverage.toFixed(2)}${x.reason ? `, ${x.reason}` : ""}: ${x.text}`).join("\n") || "keine"],
    ] as [string, string][] : []),
    ...(fast ? [
      ["Fundstellen vor der Antwort", fast.hits.map((h, i) => `${i + 1}. ${h.docName} ${h.section.split(" ")[0]}, ${h.source}, Wortabdeckung ${h.coverage.toFixed(2)}${h.dense !== null ? `, Ähnlichkeit ${h.dense.toFixed(3)}` : ""}, Satz ${h.key + 1} von ${h.sentences.length}`).join("\n") || "keine"],
      ["Art der Teilfragen", fast.trace.parts.map((x) => `${x.kind}${x.arg ? ` (${x.arg})` : ""}, Wortabdeckung ${x.coverage.toFixed(2)}${x.lexicalOk ? ", Wörter reichen" : ""}${x.densePath ? ", über Ähnlichkeit" : ""}${x.contradiction ? ", Widerspruch" : ""}: ${x.text}`).join("\n") || "keine"],
    ] as [string, string][] : []),
    ["Dauer", [fast && `Fundstellen ${fast.trace.latencyMs.total} ms`, lat && `Antwort ${lat.total} ms (${(["rewrite", "rbac", "retrieval", "generation", "nli"] as const).filter((k) => lat[k] !== undefined).map((k) => `${k} ${lat[k]}`).join(", ")})`, tr?.retrievalCached && "Suche aus dem ersten Schritt übernommen"].filter(Boolean).join("\n") || "noch offen"],
    ["Engine", `${tr?.engineMode ?? fast?.trace.engineMode ?? "noch offen"}${tr?.answerBy && tr.answerBy !== "none" ? `\nAntwort: ${tr.answerBy}` : ""}`],
  ];
  return (
    <details data-testid="details" className="border-y border-line">
      <summary className="min-h-12 py-2.5 font-semibold">Details zur Prüfung</summary>
      <dl className="grid gap-x-8 gap-y-4 pb-6 pt-1 text-base md:grid-cols-[14rem_minmax(0,1fr)] md:gap-y-3">
        {rows.map(([label, value]) => (
          <div key={label} className="md:contents">
            <dt className="font-semibold">{label}</dt>
            <dd className="whitespace-pre-line text-muted [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function TicketControl({ ticket, ticketBusy, onCreateTicket, label, link, role }: ResultProps & { label: string; link?: boolean }) {
  if (ticket)
    return (
      <div className="space-y-2">
        <Note tone="ok">Als {ticket.data.id} an das {ticket.data.queue} gemeldet{role === "L1" ? "" : ", zu sehen unter Bestand, Aufgaben"}.</Note>
        {ticket.receipt && <Remembered receipt={ticket.receipt} />}
      </div>
    );
  const El = link ? LinkButton : Button;
  return <El {...(link ? {} : { variant: "outline" as const })} onClick={onCreateTicket} disabled={ticketBusy}>{label}</El>;
}

/** A search hit or fallback was never verified as an answer, so it shows no verdict. */
function grounding(kind: string, tr: { verification?: string; nliVerified: boolean }): string {
  if (kind !== "answer") return "Nicht geprüft, keine Antwort";
  return tr.verification === "extractive" ? "Wörtlicher Auszug" : `Am Text belegt: ${tr.nliVerified ? "ja" : "nein"}`;
}
