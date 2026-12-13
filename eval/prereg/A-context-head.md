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
