# A — context head for the embedding index

**Switch:** `EMBED_CONTEXT_HEAD=1` (default off).

**Hypothesis.** A chunk of a policy often does not name its own subject: the document title and the heading do. A
question that names the subject in other words then has no lexical match and a weak dense match. Embedding
"title › heading" together with the chunk text lets the dense list find such chunks.

**General mechanism.** Holds for any outlined document: headings carry the topic, body sentences the rule. It uses no
words from any test set and nothing specific to a corpus.

**Fixed parameters (from principle).**
- Text embedded for retrieval: `<document title> › <section title>\n<chunk text>` — exactly the path line the answering
  model already sees above each span (`entry_path`), so index and prompt describe a chunk the same way.
- A heading flagged as an instruction is left out (title only), as in the prompt.
- Queries are embedded unchanged. Dense thresholds, fusion, candidate count, pack: unchanged.
- Only the retrieval index: staging (alignment, conflict pairs) keeps the plain vectors and its thresholds; what the user
  sees is unchanged.

**One configuration.** No variants (no title-only, no weighting).

**Decision rule.** Shared protocol in README.md.

## Result (2026-12-14) — FAILED, code not in the repo

Pack recall (first fact in the pack): paraphrases 22 → 23 of 32, comp_2 24 → 25 of 30, comp_1 201 → 201 of 205.
Real runs 30B, paired against `r2b-*`: paraphrases 9/32 · 3 false → 9/32 · 2 false (won 1, lost 1, no new false,
abstentions 8/8, p95 6.1 → 5.9 s); comp_2 13/30 · 0 identical (10/10, p95 7.1 → 7.1 s); comp_1 144/205 · 0 false →
141/205 · **1 new false answer (K-12)** (won 3, lost 6, abstentions 39/39, p95 7.7 → 7.5 s). Check 1 failed on comp_1;
7B and catalogue not run (fail fast). Memory 18.7 GB.
