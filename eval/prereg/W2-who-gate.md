# W, second attempt: "who" questions at the gate, on fresh questions (2027-01-01)

Fixed before the first run. **Switch:** `WHO_ANY` (off), only in the branch `tor/wer-frisch`, like the script.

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

**Result (2027-01-01, one complete run, no failed model call): passed, exactly at the limit.** Right answers 34 -> 38 of 45, bad ones 4 -> 5,
of them on unanswerable questions 3 -> 4 of 45. Five questions change. The new bad one: "Wer repariert den Kran 3?" shows who inspects it.
An earlier run was stopped after 60 questions because the computer was needed; its output was not looked at. The questions are used up.
