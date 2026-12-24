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

## Result (2026-12-14) — FAILED on latency, code not in the repo

30B, paired against `r2b-pp-30b` (paraphrases): correct 9/32 → 9/32 (won 0, lost 0); false answers 3 → 2, **0 new**,
1 fixed (PP-K-1: the second call quoted another passage, the answer was withheld); correct abstentions 8/8 → 8/8.
Latency p50 4.3 → 3.8 s, **p95 6.1 → 10.6 s** (rule: baseline + 0.3 s): every answered question pays a second full
call. Check 5 failed on the first set; comp_2, comp_1, 7B and catalogue were not run before the decision (fail fast).
The verdict stands whatever later runs show.

### After the decision, for the record only (same night, verdict unchanged)

comp_2 30B: 13/30 → 12/30 (lost D2-14), 0 false, abstentions 10/10, deterministic, p50/p95 4.6/7.1 → 6.6/12.5 s.
comp_1 30B: 144/205 → 135/205, 0 false, abstentions 39/39, p50/p95 4.9/7.7 → 8.2/13.3 s. The check removes one false
answer on the paraphrases and costs nine correct answers on comp_1 plus about double the latency.
