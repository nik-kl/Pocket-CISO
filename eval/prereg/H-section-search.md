# H: search that finds the right section inside a document (switch `SECTION_SEARCH=1`, off)

Written before the first run with bge-m3 or an answering model. One configuration; every number below was fixed on public texts.

- **Why:** on real documents the right document is usually found, the right section in it is not. A chunk of at most 600
  characters often does not say what it is about: that stands in the title or in the chunk before. A situation described
  before the question ("Ich bin … . Darf ich …?") hardly counts today.
- **Change, all behind the one switch:**
  1. A second vector per chunk: document and section title, previous chunk, chunk, next chunk of the same section. A
     neighbour with a higher clearance than the chunk stays out.
  2. Ranking: 0.7 × mean of both cosines (stretched to 0..1) + 0.3 × word score as a share of a full match, instead of
     reciprocal ranks. 12 candidates as today, at most 6 per document instead of 3 (contradiction rule: still 3).
  3. The sentences before the question belong to the search text in full. If the question alone matches less than half,
     the sentence windows are chosen again with them.
  4. The model reads the first 6 chunks as a whole in the order of the ranking, instead of 8 excerpts.
  5. The dense path may hand over a chunk of more than two sentences that shares no word with the question.
     Its threshold (0.62, on the chunk's own vector) and all checks after the model stay as they are.
- **Storage:** `vectors.json` holds twice as many vectors, built once at the first question after switching on and again
  for changed sections after an approval. Import, chunks and database do not change; switching off removes the extra vectors.

## Evidence so far (cloud, no bge-m3, no answering model)

Two public collections, 629 questions on municipal handbooks (OMoS-QA, CC BY 4.0) in German and in English and 95 own lay
questions on 15 federal laws, with snowflake-arctic-embed-l-v2 as a stand-in. Answer sentence among the texts for the model:

| | handbooks, German | handbooks, English | laws |
|---|---|---|---|
| today | 81.9 % | 55.3 % | 31.6 % |
| this switch | 92.8 % | 88.2 % | 80.0 % |

This configuration is the best of more than 18 on the same questions, so the gain is overstated. Whether the model is
asked, and whether it then answers correctly, is not covered.

## Stage a: bge-m3 only, no answering model, once

Set: the known real-document questions (90 answerable, 30 unanswerable). They are used up, so this can only stop the candidate.
"Arrives" = the model is asked and the answer sentence is among its texts. Go on only if all hold:

1. Arrives for at least 8 questions more than today (won minus lost), exact McNemar p < 0.05, and for more than the 26 of candidate K2.
2. Of the questions for which the model is asked, the share with the answer sentence among its texts is higher than today.
3. The model is asked for at most 3 more unanswerable questions than today.
4. On each known set of invented documents at most 2 questions fewer arrive than today.
5. p95 of the search without the first building of the vectors at most today + 0.1 s.

## Stage b: 30B, later, once

Same set: at least 5 correct answers more, no more false answers than today, no correct refusal lost. Known sets: no new
false answer. p95 total at most today + 0.3 s, `ollama ps` at most 22 GB.

## Decision

Only a fresh sealed set decides on switching it on; the current one is reserved for other candidates. If a stage fails, the
code goes and the result is appended here. No second configuration, no other threshold on the same questions.

## Result (2026-12-27): failed at stage a

bge-m3, no answering model. Real documents: the right passage arrives for 28 instead of 15 of 90 questions. Paraphrased
questions on the invented documents: 14 instead of 18 of 32 (check 4 allows 2 fewer). The search was slower than check 5
allows. The pull request was closed. A new candidate with its own rule: `I-section-search-2.md`.
