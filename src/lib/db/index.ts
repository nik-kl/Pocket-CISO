// SERVER ONLY. Public API of the local engine: every function is one atomic transaction and maps 1:1 to an /api/v1
// action (src/app/api/v1/route.ts). Zero native deps: fs/promises + path + crypto.

export { ensureDb } from "./store";
export { DbDamaged } from "./types";
export { authenticate, checkRole, logout } from "./auth";
export { runQuery } from "./search";
export { resolveTicket, createTicket, createSyncTicket } from "./tickets";
export { safeDocName, stageDocument, stagePolicy, approveDiff, decideReplacement, rejectDiff } from "./staging";
export { history, withdrawDocument } from "./history";
export { syncWatchedInbox } from "./inbox";
export { getSnapshot, exportReport, resetDemo } from "./report";
