# B — smaller evidence pack (cap 5, relevance order)

**Switch:** `PACK_SPANS=5` (default 8).

**Hypothesis.** Round 2 showed: with the right passage in the pack the model still answered from a neighbouring passage.
Fewer passages mean fewer wrong ones to pick; the passages cut are the least relevant ones.

**General mechanism.** Independent of corpus and wording: a shorter list of alternatives, ordered by priority.

**Fixed parameters (from principle).**
- Order: the pack already is in relevance order, not document order — per question part its selected windows first, then
  further chunks in fused rank, parts interleaved (`evidence_pack`). So "sorted by relevance" needs no code; the candidate
  is the cap alone.
- Cap 5: a question has at most four parts (`MAX_PARTS`); 5 keeps the best span of each part plus one alternative. The
  value was set by the owner before any run and is not searched.
- Token cap, neighbours, guarantees, check call: unchanged.

**One configuration.**

**Decision rule.** Shared protocol in README.md (pack recall first: stop when first-fact-in-pack drops by more than 2
questions on any set).

## Result (2026-12-14) — FAILED at pack recall, code not in the repo

First fact in the pack: paraphrases 22 → 19 of 32 (−3, stop rule: more than 2), comp_2 24 → 23 of 30, comp_1 201 → 200
of 205. No answer runs (fail fast). The right passage is too often among spans 6–8.
