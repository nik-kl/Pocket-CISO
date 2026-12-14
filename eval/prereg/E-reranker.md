# E — cross-encoder reranker (night order 3, 2026-12-14; not the night-2 "E" catalogue recall mode)

**Switch:** `RERANK_URL=http://127.0.0.1:11436` (default empty = off).

**Hypothesis.** BM25 and bi-encoder scores rank a passage without reading question and passage together. A cross-encoder
does; ordering the existing candidates by its score puts the passage that answers the question into the 8 pack slots
more often — most where the question shares no words with the text.

**General mechanism.** Joint encoding of question and passage (bge-reranker-v2-m3, multilingual, trained for passage
relevance) instead of comparing two separately computed representations. No words, no corpus knowledge, no tuning here.

**Fixed parameters (from principle).**
- Model: `bge-reranker-v2-m3`, GGUF Q8_0 (owner's approval), served by `llama-server --reranking` on 127.0.0.1:11436
  (the installed Ollama 0.40.21 has no rerank endpoint: `/api/rerank` and `/v1/rerank` answer 404).
- What is scored: per sub-question the candidates the engine already has (fused, diversified list plus fact chunks —
  no new depth). Query = the sub-question text; document = `outline path` + newline + chunk text (what the pack shows).
- What changes: only the order of the pack anchors of that sub-question (windows and ranked chunks alike), sorted by
  reranker score, ties in today's order. Pack = the first 8 as today, same token cap. No threshold: the reranker never
  removes a candidate and never opens or closes the gate. Windows, gate, contradiction rule, stage-1 hits, search-hit
  replies and every guarantee are untouched.
- Only in stage 2 and only when the model is asked. Reranker unreachable or invalid reply → today's order (logged).

**One configuration.**

**Operating cost (part of the decision).** One more service to start, watch and update (llama.cpp from Homebrew, not
Ollama); one more model file (636 MB on disk; memory measured in the run); one HTTP call per sub-question before the
answer call; the engine starts and answers without it.

**Harm check.** As in F-answer-check.md (same baselines, same six checks; memory counts Ollama plus the llama-server
process). Determinism is checked explicitly, also for the scores themselves (same request twice → same scores).

**Order, fail fast.** Pack recall without the answer call on paraphrases and both blind sets (stop rule as in night 2:
first-fact-in-pack lower than the baseline by more than 2 questions on any set) → paraphrases → blind comp_1 → blind
comp_2 → comp_2 → comp_1 → determinism. A failed check 1 or 2 ends the candidate at once; a failed latency check does
not stop the small sets, but comp_1 is then not run.

**Decision.** As in F-answer-check.md.

## Result (2026-12-14) — FAILED (one new false answer on comp_2, latency); code not in the repo

Pack recall without the answer call (first fact in the pack): paraphrases 22 → 23 of 32, blind comp_1 20 → 21 of 22,
blind comp_2 17 → 18 of 23 — stop rule not triggered. Real runs `n3E-*`, 30B, paired:

| set | correct (answerable) | false answers | correct abstentions | p95 total |
|---|---|---|---|---|
| paraphrases | 9/32 → 8/32 (won 1, lost 2) | 3 → 2 (0 new, 1 fixed) | 8/8 → 8/8 | 6.06 → 6.40 s |
| blind comp_1 | 14/22 → 14/22 (won 1, lost 1) | 2 → 1 (0 new, 1 fixed) | 7/8 → 7/8 | 6.99 → 7.43 s |
| blind comp_2 | 13/23 → 15/23 (won 2, lost 0) | 1 → 1 | 7/7 → 7/7 | 5.66 → 6.50 s |
| comp_2 | 13/30 → 12/30 (lost 1) | 0 → **1 new (D2-14)** | 10/10 → 10/10 | 7.10 → 7.60 s |

Check 1 fails on comp_2, check 4 on all four sets (+0.34 to +0.84 s; the rerank call itself takes 0.41–0.49 s at p50,
0.6–0.9 s at p95 for 12–26 candidates). comp_1, determinism of the answers and 7B were not run (protocol). Scores were
identical for the same request sent twice. Memory: llama-server 0.4–0.8 GB next to Ollama's 19.6 GB.

For the record, read after the decision: D2-14 asks for the RPO of the warehouse system (expected: 1 h). Before, the
pack led with the backup table row and the answer quoted the row with "RPO: 1 h"; reranked, a passage of the emergency
plan led and the answer was "backed up hourly (transaction logs) and daily at 23:00" — the backup rhythm instead of the
RPO value, from an allowed source. The same pattern as in A–D: a different passage in front of the model, a different
answer.

Not claimed as gain, but on record for the owner: on the 45 answerable blind questions the reranker won 3 and lost 1 and
removed one of three false answers. Whether that outweighs one more service and +0.5 s is a holdout question; the patch
is in the session notes (`pocket-ciso-candidate-E-reranker-2026-12-14.patch`, switch `RERANK_URL`).
