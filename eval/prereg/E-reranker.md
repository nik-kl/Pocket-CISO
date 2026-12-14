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
