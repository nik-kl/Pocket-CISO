# N — the gate lets every question with passages through (2026-12-26)

**Switch:** `GATE_OPEN=1` (default off). Written before any model run on these questions; the switch itself is built
only if stage 1 passes.

**Observation.** Before the model is asked, a gate per sub-question wants half of the weighted key terms of the question
in the selected sentences (`GATE_COVERAGE`, `GATE_MISSING`) or a vector similarity above `DENSE_GATE`. Its thresholds
were set on the development sets. On documents and questions from elsewhere (OMoS-QA: handbooks of three municipalities,
answer sentences marked by people; 15 federal laws with lay questions), counted without a model on `main` with the
stand-in embedding model:

| questions | gate closed | of these: marked answer sentence is in the pack |
|---|---|---|
| handbooks, German, answerable (629) | 53 (8.4 %) | 37 |
| handbooks, German, no marked answer (173) | 25 (14.5 %) | – |
| handbooks, English question on German pages, answerable (629) | 221 (35.1 %) | 116 |
| handbooks, English question, no marked answer (173) | 62 (35.8 %) | – |
| laws (95) | 23 (24.2 %; 12 with a pack) | 5 |

The gate closes about as often on questions that have an answer as on those that have none, and in most closed cases the
answer sentence was found. With the candidate ranking of H (`SECTION_SEARCH`) it closes on 27 of the 76 law questions
whose answer sentence is in the pack. Caveat: the vector path of the gate uses a threshold made for bge-m3; with the
stand-in model it opens 5 to 9 times per 629. The word path is the real one.

**Hypothesis.** The model's own `not_found`, the guarantees and the check call are the barriers that tell an answer from
a neighbouring passage. A word count before them removes questions in everyday wording and in another language than the
document without removing unanswerable ones. Letting them through adds right answers and adds unsupported answers at no
higher rate than among the questions the gate lets through today.

**General mechanism.** No threshold, no words, no corpus knowledge: one barrier less. What is shown as search hits when
no answer is confirmed stays behind the gate as today.

**One configuration.** The model is asked whenever the pack is not empty and no contradiction was found. No softer
threshold, no second variant.

**Known history.** An earlier development step asked on fused rank alone (comment in `run_query`): +6 answers with the
30B model, one false answer with a 7B model, on the development set. Not repeated unchanged: the question here is what
happens on foreign documents with the 30B model and today's guarantees.

## Stage 1 — cloud

- **Questions:** every German handbook question and every law question on which the gate of `main` is closed and the
  pack is not empty (53 answerable, 25 without marked answer, 12 laws), and 40 + 20 English questions drawn with seed
  20261227 from the 221 + 62 closed ones. 150 in all (`ids_gate.json`). With the switch off none of them is asked, so
  the comparison arm is fixed: no answer.
- **Setup** as in I: retrieval of `main`, stand-in vectors, Qwen3-30B-A3B-Instruct-2507 Q4_K_M on Ollama 0.40.26,
  `QUOTES_FIRST` off. The run mirrors `run_query` in the bench script with the gate condition removed.
- **Counted:** A = confirmed answer whose shown sentences contain a marked answer sentence (laws: the pattern of the
  expected rule); B = confirmed answer without one, on a question that has marks; C = confirmed answer on a question
  without marks. B counts correct answers from other pages too: an upper bound.
- **Pass, both, on the 90 German questions:**
  1. A ≥ 10,
  2. (B + C) / (A + B + C) is not higher than the same share among the German questions of the off arm of I on which
     the gate is open.
- **Fail:** otherwise. The file stays as a record, no switch is built.
- English questions are reported without weight: marks are on German pages and the vector path is not the real one.
- Reported besides: how many model calls are added per 100 questions (cost in time on the owner's machine), reasons of
  the guarantees. Single answers are not read before the verdict.

## Stage 2 — decides, on the owner's machine, when model runs are allowed again

Shared protocol in README.md, paired against `main`: known sets as harm check (0 new false answers, no correct abstention
lost among the unanswerable questions, p95 ≤ baseline + 0.3 s), then one paired run on a sealed set.

## Result, stage 1 (2026-12-27): not passed

150 questions, all asked, none skipped, no failed model call.

| group | questions | A | B | C |
|---|---|---|---|---|
| German handbooks, with marks | 53 | 15 | 13 | 0 |
| German handbooks, without marks | 25 | 0 | 0 | 4 |
| laws | 12 | 2 | 4 | 0 |
| **German, all** | **90** | **17** | **17** | **4** |
| English question, with marks | 40 | 14 | 6 | 0 |
| English question, without marks | 20 | 0 | 0 | 4 |

1. A = 17, at least 10 were asked for. Met.
2. (B + C) / (A + B + C) = 21/38 (55.3 %). The off arm of I gives 45/115 (39.1 %) on its 163 German questions with the
   gate open. **Not met.**

**Verdict: not passed. No switch is built.** Behind the closed gate the model finds 17 more right answers on 90
questions, but more than half of what it confirms there is unsupported, clearly worse than on the questions the gate
lets through. The gate does hold back weaker material; opening it for everything with passages is the wrong repair.

Reported besides, without weight. In 42 of the 90 German questions a marked sentence was in the pack; 17 were answered
right. Opening would add about 10 model calls per 100 German handbook questions (78 of 802). The run was resumed after
container stops as in I; the server ran with `OLLAMA_NO_CLOUD=1`. Single answers were not read.
