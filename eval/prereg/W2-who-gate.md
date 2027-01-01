# W, second attempt: "who" questions at the gate, on fresh questions (2027-01-01)

Fixed before the first run. **Switch:** `WHO_ANY` in `engine/answer/pipeline.py` (off).

**Candidate.** A "who" question today needs a passage that names a role the patterns know. If that leaves the part closed, the gate
looks once more for any passage that matches as well. Whether it names the one asked for is then for the model and the check call to say.

**Why again.** In December: right answers 2 -> 6, bad ones 0 -> 1 on the known questions it changes. Too few to decide.

**Questions, used once:** 90 new German ones (`W2-questions.jsonl`), 45 answerable and 45 that the documents do not answer. 60 on the two
sample companies, 30 on the handbooks of three regions in OMoS-QA (CC BY 4.0). Answerable ones written from randomly drawn
sentences with a duty or permission, without looking at the role patterns, before any run.

**Method.** `eval/who_compare.py`, 30B and bge-m3, every question with the switch off and on. *Right* = the shown original text contains the
marked answer. *Bad* = an answer without it, or any answer to an unanswerable question.

**Passed if** at least 3 more right answers, and at most one more bad answer per 4 more right ones. One attempt. If passed, the candidate
replaces today's rule without a switch; else it is dropped for good.
