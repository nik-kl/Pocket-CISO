# N, second attempt: the check call as a choice, on fresh questions (2027-01-01)

Fixed before the first run. Candidate, prompt and parameters as in `N-check-choice.md`, unchanged (`CHECK_CHOICE=1`).

**Why again.** In December N passed the harm check with both models on the known sets and failed only the catalogue
check, equally with the switch on and off: that step back came from a document added to the sample set, not from N.

**Questions, used once.**
- 80 own questions on the Nordwind sample documents (`N2-questions.jsonl`), half German, half English: 40 answerable, 40 near
  misses (the documents treat the topic but do not answer). Written from the documents, before any run.
- 140 German questions of OMoS-QA (CC BY 4.0; `N2-omos-ids.json`): all 20 unanswerable and 120 random answerable ones (seed 20270101)
  that no recorded earlier run of ours used.

**Method.** `eval/check_compare.py`, 30B, bge-m3: one pass of the product's query path, both check calls on the same quotes, so the
comparison is paired. *Right* = the original text shown contains the marked answer. *Bad* = an answer without it, or any answer to an
unanswerable question. Some *bad* ones are in fact fine, because people do not mark every suitable sentence; that affects both calls alike.

**Passed if, over all 220 questions,** bad answers fall by at least 5 and by at least 30 %, and the net loss of right answers is at most a
third of the bad ones removed. One attempt. If passed, the choice replaces today's call without a switch; else nothing is merged.
