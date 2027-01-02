"use client";

import { useEffect, useRef, useState, type ButtonHTMLAttributes, type FormEvent, type ReactNode } from "react";
import { CheckCircle2, ChevronLeft, Info, Monitor, Moon, Sun, X, XCircle } from "lucide-react";
import { ROLE_META, type Role } from "@/lib/mock-store";

/* Shared UI primitives — keep ALL small elements in this single file. Colors come from semantic tokens (globals.css). Nothing moves: no animations, no transitions. */

export const inputCls = "min-h-12 w-full rounded-lg border-[1.5px] border-line-strong bg-canvas px-3.5 py-2.5 text-base text-fg";

/** Who may read, in words. The level (L1 to L3) stays in the audit log and in the exports. */
export const READERS: Record<Role, string> = { L1: "Alle", L2: "IT und CISO", L3: "Nur CISO" };

/** "§3 Titel" with a space after the sign. */
export const sectionLabel = (s: string) => s.replace(/^§(?=\d)/, "§ ");

type ButtonVariant = "primary" | "danger" | "outline";

const buttonStyles: Record<ButtonVariant, string> = {
  primary: "border-brand bg-brand text-on-brand",
  danger: "border-bad bg-bad text-canvas",
  outline: "border-line-strong bg-canvas text-fg hover:bg-raised",
};

export function Button({ variant = "primary", className = "", ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant }) {
  return (
    <button
      {...props}
      className={`inline-flex min-h-12 items-center justify-center gap-2 rounded-lg border-[1.5px] px-5 py-2 text-base font-semibold disabled:cursor-not-allowed disabled:border-line-strong disabled:bg-transparent disabled:text-muted ${buttonStyles[variant]} ${className}`}
    />
  );
}

/** An action that reads like text. */
export function LinkButton({ className = "", ...props }: ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button type="button" {...props} className={`inline-flex min-h-11 items-center gap-1.5 py-1.5 text-left text-base font-semibold text-brand underline decoration-1 underline-offset-4 disabled:text-muted ${className}`} />;
}

export const BackButton = ({ children, onClick, className = "" }: { children: ReactNode; onClick: () => void; className?: string }) => (
  <LinkButton onClick={onClick} className={`-ml-1.5 mb-3 ${className}`}><ChevronLeft size={20} aria-hidden /> {children}</LinkButton>
);

export type BadgeTone = "neutral" | "ok" | "warn" | "bad";

const badgeStyles: Record<BadgeTone, string> = {
  neutral: "bg-raised text-fg",
  ok: "bg-ok-soft text-ok",
  warn: "bg-warn-soft text-warn",
  bad: "bg-bad-soft text-bad",
};

export function Badge({ tone = "neutral", children, className = "", ...rest }: { tone?: BadgeTone; children: ReactNode; className?: string }) {
  return <span {...rest} className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[15px] font-semibold leading-snug ${badgeStyles[tone]} ${className}`}>{children}</span>;
}

/** A message inside the page. It stays until the page changes. */
export function Note({ tone = "neutral", children, className = "", ...rest }: { tone?: BadgeTone; children: ReactNode; className?: string; role?: "status" | "alert" | "note"; "data-testid"?: string }) {
  return <div {...rest} className={`rounded-lg px-4 py-3 text-base [overflow-wrap:anywhere] ${badgeStyles[tone]} ${className}`}>{children}</div>;
}

/** The form of the whole app: a document is a folder with its file name on the tab. `behind` = its neighbours, still readable and one click away. */
export function Folder({ name, behind = [], onOpen, children, testId }: { name: string; behind?: string[]; onOpen?: (name: string) => void; children: ReactNode; testId?: string }) {
  return (
    <div>
      {behind.map((n, i) => {
        const tone = behind.length - i > 1 ? "bg-folder-3" : "bg-folder-2";
        return (
          <button key={n} type="button" onClick={() => onOpen?.(n)} title={n} className="relative -mb-1 block h-10 w-full text-left text-[15px] hover:underline">
            <span className={`block h-9 w-max max-w-[min(76%,26rem)] truncate rounded-t-lg px-4 leading-[34px] ${tone} ${behind.length - i > 1 ? "ml-auto" : "ml-[22%]"}`}>{n}</span>
            <span aria-hidden className={`absolute inset-x-0 bottom-0 h-2 rounded-t-lg ${tone}`} />
          </button>
        );
      })}
      <article data-testid={testId} className="relative">
        <h2 className="w-fit max-w-[94%] rounded-t-lg bg-folder px-4 pb-2 pt-2.5 text-[17px] font-semibold leading-snug [overflow-wrap:anywhere]">{name}</h2>
        <div className="rounded-lg rounded-tl-none border-[7px] border-folder bg-canvas px-4 py-5 md:border-[10px] md:px-7 md:py-6">{children}</div>
      </article>
    </div>
  );
}

/** One of several answers to a question, with what it means below. */
export function Choice({ name, checked, onChange, disabled, title, children }: { name: string; checked: boolean; onChange: () => void; disabled?: boolean; title: ReactNode; children?: ReactNode }) {
  return (
    <label className={`flex gap-3.5 rounded-lg border-[1.5px] px-4 py-3 ${disabled ? "cursor-not-allowed" : "cursor-pointer"} ${checked ? "border-brand bg-raised" : "border-line-strong"}`}>
      <input type="radio" name={name} checked={checked} onChange={onChange} disabled={disabled} className="mt-0.5 h-[22px] w-[22px] shrink-0 accent-[var(--brand)]" />
      <span className="min-w-0 [overflow-wrap:anywhere]">
        <span className="block font-semibold">{title}</span>
        {children && <span className="block text-base text-muted">{children}</span>}
      </span>
    </label>
  );
}

export function Modal({
  open, title, onClose, children, footer, wide,
}: { open: boolean; title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  useEffect(() => {
    if (!open) return;
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={onClose} role="dialog" aria-modal="true" aria-label={title}>
      <div
        className={`max-h-[90dvh] w-full overflow-y-auto rounded-xl bg-canvas shadow-pop ${wide ? "max-w-2xl" : "max-w-lg"}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 px-5 pt-5 md:px-7">
          <h2 className="pt-1.5 text-[22px] font-semibold leading-tight tracking-tight">{title}</h2>
          <button onClick={onClose} aria-label="Schließen" className="-mr-2 flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-raised">
            <X size={20} />
          </button>
        </div>
        <div className="space-y-4 px-5 py-4 md:px-7">{children}</div>
        {footer && <div className="flex flex-wrap justify-end gap-2.5 px-5 pb-6 pt-1 md:px-7">{footer}</div>}
      </div>
    </div>
  );
}

export function Tabs<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: readonly (readonly [T, string, number?])[]; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="-mx-4 flex justify-between border-b border-line md:mx-0 md:justify-start md:gap-2">
      {options.map(([id, text, count]) => (
        <button key={id} type="button" aria-pressed={value === id} onClick={() => onChange(id)}
          className={`-mb-px min-h-12 whitespace-nowrap border-b-[3px] px-0.5 text-[15.5px] font-semibold md:px-4 md:text-[17px] ${value === id ? "border-brand text-fg" : "border-transparent text-muted hover:text-fg"}`}>
          {text}{!!count && <span className="ml-1 rounded-full bg-raised px-1.5 py-0.5 text-sm text-fg md:px-2">{count}</span>}
        </button>
      ))}
    </div>
  );
}

/* ───────── Theme engine: Light / Dark / System ───────── */

type ThemeChoice = "light" | "dark" | "system";
const THEME_KEY = "pocket-ciso-theme";

const applyTheme = (c: ThemeChoice) => {
  const dark = c === "dark" || (c === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
};

export function ThemeSwitcher() {
  const [choice, setChoice] = useState<ThemeChoice | null>(null);

  useEffect(() => {
    const s = localStorage.getItem(THEME_KEY);
    setChoice(s === "light" || s === "dark" ? s : "system");
  }, []);

  useEffect(() => {
    if (!choice) return;
    applyTheme(choice);
    if (choice !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const h = () => applyTheme("system");
    mq.addEventListener("change", h);
    return () => mq.removeEventListener("change", h);
  }, [choice]);

  const opts: { v: ThemeChoice; label: string; Icon: typeof Sun }[] = [
    { v: "light", label: "Hell", Icon: Sun },
    { v: "dark", label: "Dunkel", Icon: Moon },
    { v: "system", label: "System", Icon: Monitor },
  ];
  return (
    <div role="radiogroup" aria-label="Darstellung" className="grid grid-cols-3 gap-2">
      {opts.map(({ v, label, Icon }) => (
        <button
          key={v}
          role="radio"
          aria-checked={choice === v}
          onClick={() => {
            localStorage.setItem(THEME_KEY, v);
            setChoice(v);
          }}
          className={`flex min-h-11 items-center justify-center gap-2 rounded-lg border-[1.5px] text-[15px] font-semibold ${choice === v ? "border-brand bg-raised" : "border-line-strong text-muted hover:bg-raised"}`}
        >
          <Icon size={17} aria-hidden /> {label}
        </button>
      ))}
    </div>
  );
}

/* ───────── Toast ───────── */

export interface ToastMsg {
  id: number;
  tone: "ok" | "bad" | "info";
  text: string;
}

export function Toast({ toast, onDone }: { toast: ToastMsg | null; onDone: () => void }) {
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(onDone, 4500);
    return () => clearTimeout(t);
  }, [toast, onDone]);
  if (!toast) return null;
  const Icon = toast.tone === "ok" ? CheckCircle2 : toast.tone === "bad" ? XCircle : Info;
  return (
    <div role="status" className="pointer-events-none fixed right-4 top-40 md:top-28 z-[60] flex max-w-[min(26rem,calc(100vw-2rem))] items-start gap-3 rounded-lg bg-fg px-4 py-3 text-base text-surface shadow-pop">
      <Icon size={20} className="mt-0.5 shrink-0" aria-hidden />
      <span className="[overflow-wrap:anywhere]">{toast.text}</span>
    </div>
  );
}

/* ───────── RBAC elevation (password prompt) ───────── */

const DEMO_HINT: Record<string, string> = { L2: "admin2026", L3: "ciso2026" };

export function ElevationModal({
  role, personal, demo, onClose, onSubmit,
}: { demo: boolean; role: Role | null; personal: boolean; onClose: () => void; onSubmit: (login: { password: string; email: string; newPassword: string }) => Promise<{ code: string; error: string } | null> }) {
  const [email, setEmail] = useState("");
  const [change, setChange] = useState(false); // own password: mandatory after an initial one, otherwise on request
  const [next, setNext] = useState(["", ""]);
  const [pw, setPw] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [hint, setHint] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (role) {
      setPw("");
      setChange(false);
      setNext(["", ""]);
      setError(null);
      setHint(false);
      setTimeout(() => input.current?.focus(), 30);
    }
  }, [role]);

  if (!role) return null;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (personal && change && next[0] !== next[1]) return setError("Die neuen Passwörter stimmen nicht überein.");
    setBusy(true);
    setError(null);
    const err = await onSubmit({ password: pw, email: personal ? email : "", newPassword: personal && change ? next[0] : "" });
    setBusy(false);
    if (err) {
      if (err.code === "PASSWORD_CHANGE_REQUIRED") return setChange(true); // no error: the form says what to do
      setError(err.error);
      if (err.code === "BAD_NEW_PASSWORD") return;
      setPw("");
      input.current?.focus();
    }
  };

  return (
    <Modal
      open
      title={`Anmelden als ${ROLE_META[role].label}`}
      onClose={onClose}
      footer={
        <>
          <Button variant="outline" type="button" onClick={onClose}>Abbrechen</Button>
          <Button type="submit" form="elevation-form" disabled={!pw || (personal && (!email || (change && !next[0]))) || busy}>
            {busy ? "Wird angemeldet …" : "Anmelden"}
          </Button>
        </>
      }
    >
      <form id="elevation-form" onSubmit={submit} className="space-y-3">
        <p className="text-muted">{personal && change ? "Bitte ein eigenes Passwort festlegen, mindestens 14 Zeichen." : "Der Versuch wird im Protokoll festgehalten."}</p>
        {personal && (
          <input ref={input} type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="E-Mail" aria-label="E-Mail" autoComplete="username" className={inputCls} />
        )}
        <input
          ref={personal ? undefined : input}
          type="password"
          value={pw}
          onChange={(e) => setPw(e.target.value)}
          placeholder={personal ? "Passwort" : "Rollen-Passwort"}
          aria-label={personal ? "Passwort" : "Rollen-Passwort"}
          autoComplete={personal ? "current-password" : "off"}
          className={`${inputCls} ${error ? "!border-bad" : ""}`}
        />
        {personal && change && ["Neues Passwort (mind. 14 Zeichen)", "Neues Passwort wiederholen"].map((label, i) => (
          <input key={label} type="password" value={next[i]} onChange={(e) => setNext(next.map((v, k) => (k === i ? e.target.value : v)))} placeholder={label} aria-label={label} autoComplete="new-password" className={inputCls} />
        ))}
        {personal && !change && (
          <LinkButton onClick={() => setChange(true)}>Passwort ändern</LinkButton>
        )}
        {error && (
          <p role="alert" className="font-semibold text-bad">{error}
          </p>
        )}
        {demo && !personal && <div>
          <LinkButton onClick={() => setHint((h) => !h)} aria-expanded={hint}>Demo-Passwörter</LinkButton>
          {hint && <p className="rounded-lg bg-raised px-4 py-3">admin2026 / ciso2026 <span className="text-muted">(hier: {DEMO_HINT[role]})</span></p>}
        </div>}
      </form>
    </Modal>
  );
}
