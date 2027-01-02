"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { CircleCheck, Folder as FolderIcon, MessageSquare, UserRound } from "lucide-react";
import StatelessChatView from "@/components/StatelessChatView";
import CisoDiffDashboard from "@/components/CisoDiffDashboard";
import KnowledgeAndAuditView, { type Place } from "@/components/KnowledgeAndAuditView";
import { Button, ElevationModal, Modal, Note, ThemeSwitcher, Toast, type ToastMsg } from "@/components/ui-primitives";
import {
  FALLBACK_BACKEND, L1_SESSION, ROLE_META, callApi, fetchSnapshot,
  type BackendStatus, type Role, type Session, type Snapshot,
} from "@/lib/mock-store";

type View = "chat" | "ciso" | "kb";
const SESSION_KEY = "pocket-ciso-session";
const ROLES: Role[] = ["L1", "L2", "L3"];

const START: Place = { tab: "docs", doc: null };

// App shell: owns the RBAC session, the server snapshot (single source of truth) and the active workspace.
export default function Page() {
  const [session, setSession] = useState<Session>(L1_SESSION);
  const [view, setView] = useState<View>("chat");
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [elevate, setElevate] = useState<Role | null>(null);
  const [toast, setToast] = useState<ToastMsg | null>(null);
  const [backend, setBackend] = useState<BackendStatus>(FALLBACK_BACKEND);
  const [account, setAccount] = useState(false);
  const [place, setPlace] = useState<Place>(START); // where "Bestand" is open: other views link there
  const sessionRef = useRef(session);
  sessionRef.current = session;

  const notify = useCallback((text: string, tone: ToastMsg["tone"] = "info") => setToast({ id: Date.now(), tone, text }), []);

  const closeToast = useCallback(() => setToast(null), []); // stable: otherwise every render restarts the timer

  const applySession = useCallback((s: Session) => {
    setSession(s);
    if (s.token) sessionStorage.setItem(SESSION_KEY, JSON.stringify(s));
    else sessionStorage.removeItem(SESSION_KEY);
  }, []);

  const refresh = useCallback(async () => {
    const token = sessionRef.current.token;
    const s = await fetchSnapshot(token);
    if (!s.ok) return notify(s.error, "bad");
    if (token && s.session.role !== sessionRef.current.role) {
      applySession(L1_SESSION);
      notify("Sitzung abgelaufen. Bitte neu anmelden.", "bad");
    }
    setSnap(s);
    setBackend(s.backend ?? FALLBACK_BACKEND);
  }, [applySession, notify]);

  // Live backend indicator: Python/Ollama can be started or stopped at any time.
  useEffect(() => {
    const t = setInterval(async () => {
      const r = await callApi<{ backend: BackendStatus }>("health");
      if (r.ok) setBackend(r.backend);
    }, 8000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    try {
      const raw = sessionStorage.getItem(SESSION_KEY);
      if (raw) {
        const s = JSON.parse(raw) as Session;
        if (s.token && ROLES.includes(s.role)) {
          setSession(s);
          sessionRef.current = s;
        }
      }
    } catch {}
    void refresh();
  }, [refresh]);

  const logout = useCallback(async () => {
    const token = sessionRef.current.token;
    if (token) await callApi("logout", {}, token);
    applySession(L1_SESSION);
    sessionRef.current = L1_SESSION;
    setAccount(false);
    await refresh();
    notify("Abgemeldet.", "info");
  }, [applySession, notify, refresh]);

  const submitElevation = async (login: { password: string; email: string; newPassword: string }): Promise<{ code: string; error: string } | null> => {
    const res = await callApi<{ token: string; session: Omit<Session, "token"> }>("authenticate", { role: elevate, ...login }, session.token);
    if (!res.ok) {
      void refresh();
      return res;
    }
    const next: Session = { ...res.session, token: res.token };
    applySession(next);
    sessionRef.current = next;
    setElevate(null);
    setAccount(false);
    await refresh();
    notify(`Angemeldet als ${ROLE_META[next.role].label}.`, "ok");
    return null;
  };

  const go = (v: View, to: Place = START) => {
    setView(v);
    setPlace(to);
    window.scrollTo(0, 0);
  };
  const privileged = session.role !== "L1";
  const shown: View = view === "ciso" && !privileged ? "chat" : view; // after a logout
  const pending = snap?.pendingCount ?? 0;
  const nav = [
    { v: "chat", label: "Fragen", Icon: MessageSquare, count: 0 },
    ...(privileged ? [{ v: "ciso", label: "Freigabe", Icon: CircleCheck, count: pending } as const] : []),
    { v: "kb", label: "Bestand", Icon: FolderIcon, count: 0 },
  ] as const;

  const py = backend.mode === "python";
  const ready = py && backend.ollama;
  const backendLabel = ready ? "KI-Engine bereit" : py ? "Sprachmodell nicht erreichbar" : "KI-Engine nicht erreichbar, nur Stichwortsuche";
  const status = [
    { k: "Suche", v: py ? `${backend.vectorCount ?? 0} Vektoren` : "Stichwörter" },
    { k: "Modell", v: ready && backend.llmModel ? backend.llmModel : "keines" },
    { k: "Bestand", v: `${snap?.totalChunks ?? "…"} Abschnitte, Stand ${snap?.liveVersion ?? "…"}` },
  ];

  return (
    <div className="flex min-h-dvh flex-col pb-[var(--nav)]">
      {/* always there, without a switch and without waiting for the server: nobody uses it without having seen this */}
      <p role="note" className="border-b border-line bg-warn-soft px-5 py-2 text-center text-base"><strong className="text-warn">Testversion mit KI.</strong> Antworten können falsch oder unvollständig sein. Es gilt das Originaldokument.</p>
      <header className="border-b border-line bg-canvas">
        <div className="mx-auto flex h-16 max-w-[78rem] items-center gap-8 px-5 md:px-6">
          <span className="text-[19px] font-semibold tracking-tight">Pocket CISO</span>
          <nav aria-label="Bereiche" className="fixed inset-x-0 bottom-0 z-20 flex h-[var(--nav)] border-t border-line bg-canvas pb-[env(safe-area-inset-bottom)] md:static md:h-full md:gap-1 md:border-0 md:pb-0">
            {nav.map(({ v, label, Icon, count }) => (
              <button key={v} onClick={() => go(v)} aria-current={shown === v ? "page" : undefined}
                className={`relative flex flex-1 flex-col items-center justify-center gap-0.5 border-t-[3px] text-sm font-semibold md:flex-none md:flex-row md:gap-2.5 md:border-b-[3px] md:border-t-0 md:px-4 md:pt-[3px] md:text-[17px] ${shown === v ? "border-brand text-fg" : "border-transparent text-muted hover:text-fg"}`}>
                <Icon size={20} aria-hidden /> {label}
                {count > 0 && <span className="absolute left-[calc(50%+10px)] top-1 min-w-[22px] rounded-full bg-brand px-1.5 text-center text-sm leading-[22px] text-on-brand md:static">{count}<span className="sr-only"> ausstehend</span></span>}
              </button>
            ))}
          </nav>
          <button onClick={() => setAccount(true)} aria-haspopup="dialog" className="ml-auto flex min-h-11 items-center gap-2 text-base font-semibold text-muted hover:text-fg">
            <UserRound size={19} aria-hidden /> {privileged ? ROLE_META[session.role].label : "Anmelden"}
          </button>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[78rem] flex-1 px-5 py-6 md:px-6 md:py-9">
        {!ready && <Note tone="warn" role="status" className="mb-6">{backendLabel}. {py ? "Fragen liefern nur Fundstellen, keine Antworten." : "Antworten, Einreichen und Freigeben gehen erst wieder, wenn sie läuft."}</Note>}
        {/* stays mounted: the question is still there after a look at the whole document */}
        <div hidden={shown !== "chat"}><StatelessChatView active={shown === "chat"} session={session} snap={snap} notify={notify} onElevate={setElevate} onOpenDoc={(doc) => go("kb", { tab: "docs", doc })} /></div>
        {shown === "ciso" && <CisoDiffDashboard session={session} snap={snap} refresh={refresh} notify={notify} engine={py} onOpenTasks={() => go("kb", { tab: "tasks", doc: null })} />}
        {shown === "kb" && <KnowledgeAndAuditView session={session} snap={snap} refresh={refresh} notify={notify} place={place} onPlace={(to) => go("kb", to)} />}
      </main>

      <Modal open={account && !elevate} title={privileged ? ROLE_META[session.role].label : "Anmelden"} onClose={() => setAccount(false)}>
        {privileged ? (
          <>
            {snap?.personalLogin.includes(session.role) && <p className="text-muted [overflow-wrap:anywhere]">{session.email}</p>}
            <Button variant="outline" className="w-full" onClick={() => void logout()}>Abmelden</Button>
          </>
        ) : <p className="text-muted">Fragen stellen geht ohne Anmeldung. Dokumente einreichen kann die IT-Administration, freigeben nur der CISO.</p>}
        {ROLES.filter((r) => r !== "L1" && r !== session.role).map((r) => (
          <Button key={r} variant={privileged ? "outline" : "primary"} className="w-full" onClick={() => setElevate(r)}>Als {ROLE_META[r].label} anmelden</Button>
        ))}
        <div className="space-y-2 border-t border-line pt-4">
          <h3 className="font-semibold">Darstellung</h3>
          <ThemeSwitcher />
        </div>
        <div className="space-y-1 border-t border-line pt-4 text-base">
          <h3 className="text-[17px] font-semibold">Systemstatus</h3>
          <p data-testid="backend-status" data-mode={backend.mode} title={backend.engineMode} className={`font-semibold ${ready ? "text-ok" : "text-warn"}`}>{backendLabel}</p>
          {privileged && status.map((r) => <p key={r.k} className="text-muted [overflow-wrap:anywhere]">{r.k}: {r.v}</p>)}
        </div>
      </Modal>
      <ElevationModal demo={!!snap?.demo} role={elevate} personal={!!elevate && !!snap?.personalLogin.includes(elevate)} onClose={() => setElevate(null)} onSubmit={submitElevation} />
      <Toast toast={toast} onDone={closeToast} />
    </div>
  );
}
