# N — check call as a choice between two statements (2026-12-26)

**Switch:** `CHECK_CHOICE=1` (default off). Not run on the product's sets yet: model runs are paused.

**Hypothesis.** The check call (`quote_answers`) asks a yes/no question and the model agrees too often: it passes
passages that sound like the question but answer another one. Asked to choose between two statements, with the
rejecting statement first, it withholds more of them and loses few correct answers. Aim: fewer false answers at the
same cost (one call, one token).

**General mechanism.** Two known response tendencies of language models as judges: they agree with a yes/no question
(agreeableness, Jain et al., arXiv 2510.11822) and, between listed options, lean to the first (selection bias in
multiple choice). The first is removed by not asking yes/no, the second is pointed at the safe side. No words from
the documents, no corpus knowledge, no extra call.

**Where the idea comes from (stand-in data, not the product's sets).** Cloud bench of 2026-12-26: OMoS-QA (CC BY 4.0),
German questions on German and English pages, the product's 30B, 378 questions, of them 138 unanswerable as annotated
and 120 with their answer sentences removed from the page. Of 255 answers with a known label (109 correct, 146 false):

| check | correct passed | false passed | AUROC |
|---|---|---|---|
| yes/no as today | 96 | 83 | 0.76 |
| two statements, accepting one first | 105 | 106 | 0.77 |
| two statements, rejecting one first (this candidate) | 94 | 52 | 0.83 |

Paired difference in AUROC to today's call: +0.07 [+0.03, +0.12]. The wordings were fixed before that run. Other
texts, no policies: this is a reason to test, not a result.

**Fixed parameters.**
- Same call as today: no system prompt, temp 0, seed 7, max 3 tokens, same three lines `Frage` / `Teilfrage` / `Zitat`.
- Prompt (written once, never revised):

  ```
  Was trifft zu?
  A: Das Zitat behandelt ein verwandtes Thema, beantwortet aber diese Teilfrage nicht.
  B: Das Zitat enthält die Antwort auf genau diese Teilfrage.
  Antworte nur A oder B.
  ```
- Only a reply that starts with `B` passes; anything else, or no reply, rejects.

**Decision rule.** Shared protocol of this folder (harm check on the known sets, fail fast), with one addition fixed
here: the candidate must also not lose more than 2 correct answers on any known set. The gain is decided on the
sealed set only, one attempt: fewer false answers than the baseline and not fewer correct ones by more than the
false ones it removes.

**Expected failure.** On the product's own documents the check call was the only reason for 14 rejections (8 correct,
6 false): the candidate may reject more of both. If it loses more correct answers than it removes false ones, it fails.
