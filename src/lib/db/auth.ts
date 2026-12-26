// SERVER ONLY. Stateless HMAC session tokens, RBAC checks, sampled denial audit, login with backoff.
import crypto from "crypto";
import { ROLE_RANK, type AuditLog, type Role } from "../mock-store";
import { accountsHash, accountsIntact, findAccount, hasAccounts, passwordMatches, setPassword } from "./accounts";
import { appendAudit } from "./audit";
import { MIN_PASSWORD_LENGTH, authSecret, credential } from "./credentials";
import { transact } from "./store";
import { Actor, Db, Fail, R, TOKEN_TTL_MS, fail, g, sha256, nowIso } from "./types";

/* ───────────────────────── Auth (HMAC session tokens) ───────────────────────── */

const mac = (secret: string, payload: string) => crypto.createHmac("sha256", secret).update(payload).digest("hex");

// ROLE.expiry.mac for a shared role login, ROLE.expiry.base64url(email).mac for a person
function signToken(secret: string, role: Role, email?: string): string {
  const payload = `${role}.${Date.now() + TOKEN_TTL_MS}${email ? `.${Buffer.from(email).toString("base64url")}` : ""}`;
  return `${payload}.${mac(secret, payload)}`;
}

function verifyToken(secret: string, token: string | null): { role: "L2" | "L3"; email: string | null } | null {
  if (!token) return null;
  const parts = token.split(".");
  if (parts.length !== 3 && parts.length !== 4) return null;
  const [role, exp] = parts;
  const sig = parts.at(-1);
  if ((role !== "L2" && role !== "L3") || !exp || !sig) return null;
  const given = Buffer.from(sig, "utf8");
  const expected = Buffer.from(mac(secret, parts.slice(0, -1).join(".")), "utf8");
  if (given.length !== expected.length || !crypto.timingSafeEqual(given, expected)) return null;
  return Number(exp) > Date.now() ? { role, email: parts.length === 4 ? Buffer.from(parts[2], "base64url").toString() : null } : null;
}

const sharedUser = (db: Db, role: Role) => db.users.find((u) => u.role === role)!;

export function actorFor(db: Db, token: string | null): Actor {
  const valid = verifyToken(authSecret(), token);
  if (valid && !db.meta.revokedTokens?.[sha256(token!)] && accountsIntact(db)) {
    const issued = Number(token!.split(".")[1]) - TOKEN_TTL_MS;
    if (valid.email) {
      const account = findAccount(db, valid.email);
      if (account && !account.disabled && account.role === valid.role && issued >= account.since) return { email: account.email, role: account.role };
    } else if (!hasAccounts(db, valid.role) && issued >= (db.meta.passwordMarks?.[valid.role]?.since ?? 0)) return { email: sharedUser(db, valid.role).email, role: valid.role };
  }
  return { email: sharedUser(db, "L1").email, role: "L1" };
}

// Denials are sampled: at most one audit entry per (actor, action, target-prefix) per minute; the next entry reports how many were dropped.
// This keeps anonymous callers from growing / rewriting the audit file at will while every distinct denial class stays visible.
const DENIAL_WINDOW_MS = 60_000;
export function appendDenial(db: Db, e: { actor: string; role: AuditLog["role"]; action: string; target: string; detail: string }): void {
  const state = (g.__pcDenials ??= {});
  const key = `${e.actor}|${e.action}|${e.target.split(":")[0]}`;
  const now = Date.now();
  const prev = state[key];
  if (prev && now - prev.at < DENIAL_WINDOW_MS) {
    prev.n += 1;
    return;
  }
  state[key] = { at: now, n: 0 };
  const dropped = prev?.n ? ` (+${prev.n} gleichartige Ablehnungen unterdrückt)` : "";
  const entry = { ...e, status: "DENIED" as const, detail: `${e.detail}${dropped}` };
  if (e.action !== "RBAC_DENIED") return void appendAudit(db, entry);
  const asked = (db.denied_questions ??= []); // a list of its own for L3: every reader of the audit log needs its whole chain
  asked.push({ id: `DEN-${String(asked.length + 1).padStart(4, "0")}`, timestamp: nowIso(), ...entry, prevHash: "", hash: "" });
}

// Returns the actor, or a Fail (and an audit entry) when the role is insufficient.
export function authorize(db: Db, token: string | null, need: Role, action: string, target: string): Actor | Fail {
  const a = actorFor(db, token);
  if (ROLE_RANK[a.role] >= ROLE_RANK[need]) return a;
  appendDenial(db, { actor: a.email, role: a.role, action: "ACCESS_DENIED", target: `${action}:${target}`, detail: `Erfordert ${need}` });
  return fail(403, "FORBIDDEN", `Dafür ist eine Anmeldung als ${need} nötig.`);
}

const LOGIN_WINDOW_MS = 15 * 60_000;

// Per-(client, login) limit (login = role or personal address) with exponential backoff, plus a higher per-account ceiling so an attacker cannot trivially lock out L3.
function loginRetryAfterMs(client: string, login: string): number {
  const now = Date.now();
  const fails = (g.__pcFails ??= {});
  if (Object.keys(fails).length > 5000) for (const k of Object.keys(fails).slice(0, 1000)) delete fails[k]; // addresses are free text
  const person = login.includes("@"); // whoever knows an address may slow its login down, not shut it out
  const check = (key: string, limit: number, maxWait = LOGIN_WINDOW_MS) => {
    const recent = (fails[key] ??= []).filter((t) => now - t < LOGIN_WINDOW_MS);
    fails[key] = recent;
    if (recent.length < limit) return 0;
    const backoff = Math.min(maxWait, 30_000 * 2 ** (recent.length - limit));
    return Math.max(0, recent[recent.length - 1] + backoff - now);
  };
  return Math.max(check(`ip:${client}|${login}`, client === "direct" ? 30 : 5, client === "direct" && person ? 60_000 : undefined), check(`acct:${login}`, 30, person ? 60_000 : undefined)); // "direct" = no trusted proxy: one shared bucket, so only the account ceiling applies
}

const noteFailure = (client: string, login: string) => {
  for (const key of [`ip:${client}|${login}`, `acct:${login}`]) (g.__pcFails![key] ??= []).push(Date.now());
};

type Login = R<{ token: string; session: { role: Role; email: string; clearance: string } }>;

// A person: the account decides the role. `newPassword` replaces the password in the same step and is mandatory for an initial one.
function authenticatePerson(db: Db, requester: Actor, email: string, password: string, newPassword: string, client: string): Login {
  const wait = loginRetryAfterMs(client, email);
  if (wait > 0) return fail(429, "RATE_LIMITED", `Zu viele Fehlversuche. Bitte ${Math.ceil(wait / 1000)} s warten.`);
  const account = findAccount(db, email);
  const expired = !!account?.initialUntil && Date.now() > account.initialUntil;
  if (!passwordMatches(account, password.slice(0, 256)) || !account || account.disabled || expired) {
    noteFailure(client, email);
    const entry = { actor: requester.email, role: requester.role, action: "AUTH_ELEVATION_FAILED" };
    // an unknown address is not repeated in the log: people type their password into the wrong field
    if (account) appendAudit(db, { ...entry, target: `→ ${account.role} (${email})`, status: "FAILED", detail: account.disabled ? "Konto gesperrt" : expired ? "Startpasswort abgelaufen" : "Ungültiges Passwort" });
    else {
      db.meta.unknownLoginAt = Date.now(); // saves the file as for a known address: the response time does not tell them apart
      appendDenial(db, { ...entry, target: "→ unbekanntes Konto", detail: "Kein gültiges Konto mit dieser E-Mail" });
    }
    return fail(401, "INVALID_CREDENTIALS", "E-Mail oder Passwort falsch.");
  }
  if (!newPassword && account.initialUntil) return fail(403, "PASSWORD_CHANGE_REQUIRED", "Bitte jetzt ein eigenes Passwort festlegen.");
  if (newPassword) {
    if (newPassword.length < MIN_PASSWORD_LENGTH || newPassword.length > 256 || newPassword === password)
      return fail(400, "BAD_NEW_PASSWORD", `Das neue Passwort braucht ${MIN_PASSWORD_LENGTH} bis 256 Zeichen und muss sich vom alten unterscheiden.`);
    setPassword(account, newPassword);
    appendAudit(db, { actor: email, role: account.role, action: "PASSWORD_CHANGED", target: email, status: "SUCCESS", detail: `Ältere Sitzungen beendet; Konten ${accountsHash(db)}` });
  }
  g.__pcFails![`ip:${client}|${email}`] = [];
  const clearance = sharedUser(db, account.role).clearance;
  appendAudit(db, { actor: email, role: account.role, action: "AUTH_ELEVATION_SUCCESS", target: `→ ${account.role} (${clearance})`, status: "SUCCESS", detail: `Sitzung ${TOKEN_TTL_MS / 3600000} h gültig` });
  return { ok: true as const, token: signToken(authSecret(), account.role, email), session: { role: account.role, email, clearance } };
}

export function authenticate(token: string | null, role: string, password: string, client = "local", email = "", newPassword = ""): Promise<Login> {
  return transact((db): Login => {
    const requester = actorFor(db, token);
    if (!accountsIntact(db)) return fail(503, "ACCOUNTS_ALTERED", "Die Kontenliste passt nicht zum Audit-Log. Anmeldungen sind gesperrt. Bitte die Administration informieren (Betriebsanleitung, Abschnitt 6).");
    const address = email.trim().toLowerCase().slice(0, 254);
    if (address) return authenticatePerson(db, requester, address, password, newPassword, client);
    if (hasAccounts(db, role)) return fail(403, "PERSONAL_LOGIN_REQUIRED", "Für diese Rolle gibt es persönliche Konten. Bitte mit E-Mail und eigenem Passwort anmelden.");
    const user = db.users.find((u) => u.role === role && u.requiresPassword);
    if (!user || (user.role !== "L2" && user.role !== "L3")) return fail(400, "BAD_ROLE", "Für diese Rolle ist keine Anmeldung möglich.");

    const wait = loginRetryAfterMs(client, user.role);
    if (wait > 0) return fail(429, "RATE_LIMITED", `Zu viele Fehlversuche. Bitte ${Math.ceil(wait / 1000)} s warten.`);

    const cred = credential(user.role);
    const given = crypto.scryptSync(typeof password === "string" ? password.slice(0, 256) : "", cred.salt, 64);
    if (!crypto.timingSafeEqual(given, cred.hash)) {
      noteFailure(client, user.role);
      appendAudit(db, { actor: requester.email, role: requester.role, action: "AUTH_ELEVATION_FAILED", target: `→ ${user.role} (${user.email})`, status: "FAILED", detail: "Ungültiges Passwort" });
      return fail(401, "INVALID_CREDENTIALS", "Falsches Passwort.");
    }
    g.__pcFails![`ip:${client}|${user.role}`] = [];
    appendAudit(db, { actor: user.email, role: user.role, action: "AUTH_ELEVATION_SUCCESS", target: `→ ${user.role} (${user.clearance})`, status: "SUCCESS", detail: `Sitzung ${TOKEN_TTL_MS / 3600000} h gültig` });
    return { ok: true as const, token: signToken(authSecret(), user.role), session: { role: user.role, email: user.email, clearance: user.clearance } };
  });
}

export function logout(token: string | null): Promise<R<object>> {
  return transact((db) => {
    const a = actorFor(db, token);
    if (a.role !== "L1") {
      const alive = Object.entries(db.meta.revokedTokens ?? {}).filter(([, exp]) => exp > Date.now());
      db.meta.revokedTokens = { ...Object.fromEntries(alive), [sha256(token!)]: Number(token!.split(".")[1]) };
      appendAudit(db, { actor: a.email, role: a.role, action: "AUTH_LOGOUT", target: "→ L1", status: "SUCCESS", detail: "Sitzung beendet" });
    }
    return { ok: true as const };
  });
}

export function checkRole(token: string | null, need: Role): Promise<R<{ authorized: true }>> {
  return transact((db) => {
    const a = actorFor(db, token);
    return ROLE_RANK[a.role] >= ROLE_RANK[need]
      ? { ok: true as const, authorized: true as const }
      : fail(403, "FORBIDDEN", `Dafür ist eine Anmeldung als ${need} nötig.`);
  });
}
