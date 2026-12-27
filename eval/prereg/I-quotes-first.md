# I — quotes before the answer (2026-12-26)

**Switch:** `QUOTES_FIRST=1` (default off).

**Observation.** The structured call asks for `question`, `quotes`, `status`, `answer`, `type` per sub-question, in that
order: copy the sub-question, copy the quotes, decide whether they state what is asked, then phrase the answer "with the
words of the quotes". Ollama emits the keys of a JSON schema in alphabetical order (`engine/answer/structured.py` notes
it; a two-key test on Ollama 0.40.26 confirms it). So the model writes `answer` first: before it has copied the
sub-question, before it has chosen a quote and before it has decided whether the passages answer at all. Every later
field is then written to fit a sentence that already stands.

**Hypothesis.** With the answer after quotes and status, (1) the phrasing follows the quotes, so fewer correct answers
are dropped by the guarantees (a number, role, negation or modality the quotes lack), and (2) the status is decided on
the quotes and not on a sentence already written, so the model does not answer more often from a neighbouring passage.

**General mechanism.** Order of generation in an autoregressive model. No words, no corpus knowledge.

**Fixed parameters (from principle).**
- The answer key is named `the_answer`: it sorts after `status` and before `type`, so the order is question, quotes,
  status, the_answer, type on a server that sorts keys and on one that keeps the declared order. `ask()` hands it back
  as `answer`.
- The instruction text is the same; only the three places that name the key use the new name.
- Pack, guarantees, check call, sampling: unchanged.

**One configuration.** No other key names, no other order, no change to the instruction.

## Stage 1 — cloud, without the owner's machine

- **Questions:** 260 from OMoS-QA (pages of three municipalities' handbooks for newcomers, German documents, answer
  sentences marked by people; CC BY 4.0), drawn once with seed 20261226 before any model run: 150 German and 50 English
  questions with marked answer sentences, 30 German and 30 English ones without. Four further questions outside the
  sample were used to see that the script runs; they are not counted.
- **Both arms** share the retrieval of `main` (stand-in embedding model snowflake-arctic-embed-l-v2, cached vectors) and
  the model: Qwen3-30B-A3B-Instruct-2507 Q4_K_M (GGUF from Docker Hub) on Ollama 0.40.26, CPU, one request at a time,
  temperature 0, seed 7. The weights file may differ from the one on the owner's machine.
- **Counted per question:** *right* = a confirmed answer whose shown sentences contain a marked answer sentence;
  *unsupported* = a confirmed answer on a question without marked answer sentences, or one whose shown sentences
  contain none. Marks cover one page per question, so *unsupported* counts some correct answers from other pages as
  well, in both arms alike. It is an upper bound, not the number of false answers.
- **Pass, all three:**
  1. right: won minus lost ≥ 5 and exact McNemar p < 0.05 (two-sided),
  2. confirmed answers on the 60 questions without marked answer sentences: not more than with the switch off,
  3. share of unsupported among all confirmed answers: not higher than with the switch off.
- **Fail:** the switch and this file's result stay as a record; the code goes if stage 2 is not run.
- Single answers are not read before the decision. Reported besides, without weight in the decision: reasons of the
  guarantees per arm, answers per language.

## Stage 2 — decides, on the owner's machine, when model runs are allowed again

Shared protocol in README.md, paired against `main`: known sets as harm check (0 new false answers, no correct
abstention lost, p95 ≤ baseline + 0.3 s, memory ≤ 22 GB, deterministic), then one paired run on the sealed set. The
expected cost is none: the same fields, the same number of calls.

## Result, stage 1 (2026-12-27): not passed

260 questions in both arms, none skipped. The model was asked on 215 questions in each arm.

| | switch off | switch on |
|---|---|---|
| confirmed answers | 141 | 142 |
| right | 76 | 84 |
| unsupported | 65 | 58 |
| confirmed on the 60 questions without marked answer sentences | 23 | 24 |

1. right: won 13, lost 5, exact McNemar p = 0.096. Net +8 meets the first half, p < 0.05 is **not met**.
2. confirmed without marked answer sentences: 23 off, 24 on. **Not met.**
3. share of unsupported among confirmed: 65/141 (46.1 %) off, 58/142 (40.8 %) on. Met.

**Verdict: not passed.** The direction fits the hypothesis (more right answers, fewer unsupported ones), but the sample
does not separate it from chance, and the switch did not lower the answers on questions without marked sentences.

Reported besides, without weight. German questions: right 70 off, 77 on. English questions (asked against the German
pages, so cross-lingual): right 6 off, 7 on. Key order as intended: answer first with the switch off in every call,
answer after quotes and status with the switch on. Longest prompt 1,863 tokens.

Notes on the run.
- Restarted once after 3 questions to add logging of token probabilities (results deleted and started again) and once
  after 6 questions per arm to extend that logging (results kept). Logging does not change the output.
- The cloud container stopped three times (after 69/73, 77/81 and 163/167 questions off/on). Each time the run resumed
  where it stood. From the second resume on the server ran with `OLLAMA_NO_CLOUD=1`.
- Two model calls, each the first after a resume, hit the 300 s timeout while the model was loading (one per arm). Both
  questions were repeated alone in their arm afterwards; the table holds the repeated results. With the timed-out
  records instead the counts are won 14, lost 5, p = 0.064, and 23 against 23 in criterion 2: not passed either way.
- Single answers were not read.

By the rule the switch stays as a record. Stage 2 was not run.
