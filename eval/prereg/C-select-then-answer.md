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
