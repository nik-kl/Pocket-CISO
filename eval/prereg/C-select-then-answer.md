# C — select first, then answer

**Switch:** `SELECT_FIRST=1` (default off).

**Hypothesis.** Choosing which passage answers and phrasing an answer are two tasks. Asked only for the numbers of the
answering passages (very short output), the model compares passages with the question before any phrasing pulls it to a
neighbour; the answer call then cannot quote a passage that was not selected.

**General mechanism.** Task decomposition; no words, no corpus knowledge.

**Fixed parameters (from principle).**
- Call 1: same question, context and pack text as today; JSON schema `{"spans": ["S2", …]}`, at most as many as the pack
  holds; temp 0, same seed, 60 output tokens. Instruction: name the passages that state what the question (or one of its
  parts) asks; none if none does.
- Call 2: today's structured call, unchanged, on the selected entries only (each entry already carries its neighbouring
  sentences), renumbered in pack order.
- Call 1 returns no valid span → no call 2, every part not_found (search hits as today).
- Guarantees and check call after call 2: unchanged.

**One configuration.** No retry, no second selection prompt.

**Decision rule.** Shared protocol in README.md. Latency is expected to rise (one more call); it is measured and reported
as is.

## Result (2026-12-14) — FAILED on the paraphrases, code not in the repo

30B, paired against `r2b-pp-30b`: 9/32 → 7/32 correct answers (all 40: 17 → 14 right; won 1, lost 4); false answers
3 → 4 with **2 new (PP-B-3, PP-O-11)**, 1 fixed; correct abstentions 8/8 → 7/8; p95 6.1 → 6.6 s. Checks 1, 2 and 5
failed; comp_2, comp_1, 7B and catalogue not run (fail fast). The selection call does not protect against a
neighbouring passage: it selects it, and the answer call then has nothing else to quote.
