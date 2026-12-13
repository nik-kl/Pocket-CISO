# D — order consistency

**Switch:** `ORDER_CHECK=1` (default off).

**Hypothesis.** An answer that depends on where a passage stands in the pack is a position effect, not a finding. If the
model, given the same passages in reverse order, does not quote the same passage, the answer is not shown.

**General mechanism.** Self-consistency under a meaning-preserving change of the input; no words, no corpus knowledge.

**Fixed parameters (from principle).**
- Second structured call (same prompt, temp 0, same seed) with the pack reversed; only when the first call has at least
  one part that passed all guarantees (abstentions cost nothing).
- A part stays answered only if one of its shown passages (same pack entry, same source sentences, located with the same
  `passage` function) is also quoted by an answered part of the second call. Otherwise it becomes not_found; with no
  answered part left the reply is search hits only, as today.
- The second call never adds or changes an answer.

**One configuration.**

**Decision rule.** Shared protocol in README.md. Latency: one more full call per answered question — measured honestly;
if p95 breaks the rule the candidate fails and that is the result.
