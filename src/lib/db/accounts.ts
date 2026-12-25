// SERVER ONLY. Personal accounts for L2/L3 (created with `npm run accounts`, engine/accounts.py; mirrored in engine/store.py).
import crypto from "crypto";
import { anchorOf, verifyChain } from "./audit";
import { authSecret } from "./credentials";
import { type Account, Db, sha256 } from "./types";

const hmac = (payload: string) => crypto.createHmac("sha256", authSecret()).update(payload).digest("hex");

const same = (a: string, b: string) => {
  const [x, y] = [Buffer.from(String(a), "utf8"), Buffer.from(b, "utf8")];
  return x.length === y.length && crypto.timingSafeEqual(x, y);
};

// The secret signs every entry: write access to the database file alone does not make an account.
const fields = (a: Account) => JSON.stringify([a.email, a.role, a.salt, a.hash, a.initialUntil, a.disabled, a.since]);
const signature = (a: Account) => hmac(`account|${fields(a)}`);

const passwordHash = (password: string, salt: string) => hmac(`account-password|${crypto.scryptSync(password.normalize("NFC"), Buffer.from(salt, "hex"), 64).toString("hex")}`);

// The audit log records the list with every change. An emptied list or an older entry put back does not match it: then nobody
// gets L2 or L3, also not with the shared password (repair: `npm run accounts -- accept`). The record counts only if the log
// from there to its signed head is unchanged. An installation without accounts is not checked.
export const accountsHash = (db: Db) => sha256((db.accounts ?? []).map((a) => fields(a) + a.sig).join("|"));

export function accountsIntact(db: Db): boolean {
  for (let i = db.audit_logs.length - 1; i >= 0; i--) {
    const e = db.audit_logs[i];
    const m = e.action.startsWith("ACCOUNT_") || e.action === "PASSWORD_CHANGED" ? /Konten ([0-9a-f]{64})$/.exec(e.detail) : null;
    if (m) return m[1] === accountsHash(db) && verifyChain(db.audit_logs.slice(i), e.prevHash).valid && db.meta.auditAnchor === anchorOf(db.audit_logs.length, db.audit_logs.at(-1)!.hash);
  }
  return !db.accounts?.length;
}

// One account is enough, locked or not: from then on the shared password of that role is off for good.
export const hasAccounts = (db: Db, role: string) => !!db.accounts?.some((a) => a.role === role);

export const findAccount = (db: Db, email: string): Account | undefined => db.accounts?.find((a) => a.email === email && same(a.sig, signature(a)));

const NOBODY = { salt: "00".repeat(16), hash: "" };

// An unknown address costs the same time as a wrong password.
export function passwordMatches(account: Account | undefined, password: string): boolean {
  const { salt, hash } = account ?? NOBODY;
  return same(hash, passwordHash(password, salt)) && !!account;
}

export function setPassword(account: Account, password: string): void {
  account.salt = crypto.randomBytes(16).toString("hex");
  account.hash = passwordHash(password, account.salt);
  account.initialUntil = 0;
  account.since = Date.now();
  account.sig = signature(account);
}
