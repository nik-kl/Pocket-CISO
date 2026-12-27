# I: section search, second candidate (switch `SECTION_SEARCH=1`, off)

Written before the first run with bge-m3 or an answering model. One configuration. Candidate H failed and stays failed;
this one starts anew with its own rule.

## Why H lost on short, paraphrased questions

Not read from single cases but from how H is built, then counted in the cloud with a stand-in model:

- Today half of the candidates' rank comes from the words. The chunks with the best word hits are therefore always among
  the 12 candidates, and the lexical floor (the door to the model) judges windows from candidates only.
- H ranks by meaning with a word score that is small unless most words match. A short question in other words than the
  document matches few words, so the chunks with those few hits drop out of the candidates, no window reaches the floor
  and the model is not asked. With the stand-in model: asked for 13 instead of 22 of the 32 paraphrases; all 7 losses were
  questions that were no longer asked.
- Second flaw of the same kind: H filled the texts for the model by rank only. The chunk that had opened the door could be
  missing from them.
- Time: the windows of all chunks were put together again for every question.

## Change against H

1. Today's candidates stay, behind the new ones. The door judges both. The contradiction rule sees exactly today's
   candidates.
2. The texts for the model follow the new ranking, but the chunks whose windows opened the door are always among them
   (they take the last places of the part's share).
3. The windows are put together once per corpus.

Everything else as in H (`H-section-search.md`): second vector per chunk, 0.7 meaning + 0.3 word share, up to 6 per
document, situation before the question in full, 6 whole chunks, threshold 0.62 unchanged. Storage as in H: twice as many
vectors in `vectors.json`, nothing else.

## Evidence so far (cloud, stand-in model, no answering model)

Known questions were run once after the change, not used to shape it. "Arrives" = model asked and first fact among its texts.

| | today | H | this |
|---|---|---|---|
| paraphrases, 32 answerable | 16 | 10 | 17 |
| comp_1, 205 answerable | 179 | 176 | 180 |
| comp_2, 30 answerable | 22 | 23 | 24 |
| unanswerable questions asked (5 known sets, 72) | 43 | 36 | 43 |
| handbooks German, answer sentence in the texts | 81.9 % | 92.8 % | 92.5 % |
| laws, answer sentence in the texts | 31.6 % | 80.0 % | 74.7 % |

## Stage a: bge-m3 only, once

Same sets and counting as for H. Go on only if all hold:

1. Real documents (90 answerable): arrives for at least 8 questions more than today, exact McNemar p < 0.05. These
   questions are used up; passing is a hint, not proof.
2. Paraphrases: at most 1 question fewer arrives than today. Every other known set: at most 2 fewer.
3. The model is asked for at most 3 more unanswerable questions than today, over all known sets together.
4. p95 of the search (vectors built before) at most today + 0.1 s.

## Stage b: 30B, once, known questions

No more false answers than today on any set, no correct refusal lost, at least 5 correct answers more on the real
documents. p95 total at most today + 0.3 s, `ollama ps` at most 22 GB.

## Decision

Switching it on needs a fresh sealed set. If a stage fails, the code goes and the result is appended here. No second
configuration on the same questions.
