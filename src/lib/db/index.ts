// SERVER ONLY. Public API of the local engine: every function is one atomic transaction and maps 1:1 to an /api/v1
// action (src/app/api/v1/route.ts). Zero native deps: fs/promises + path + crypto.

export { ensureDb } from "./store";
export { DbDamaged } from "./types";
export { authenticate, checkRole, logout } from "./auth";
export { runQuery } from "./search";
export { resolveTicket, createTicket, ticketReplies, createSyncTicket, rejectDiff } from "./tickets";
export { approveAnswer, approvedAnswer, endAnswer } from "./answers";
export { history, reviewDocument, withdrawDocument } from "./history";
export { getSnapshot, exportReport, resetDemo } from "./report";
