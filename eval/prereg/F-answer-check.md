# F — answer check call (night order 3, 2026-12-14)

**Switch:** `ANSWER_CHECK=1` (default off).

**Hypothesis.** Some false answers pass every guarantee because each step judges only its own piece. One more short
call that sees what the user will see — the question as typed and the sentences shown as its answer — and nothing else
withholds a share of them. Aim: fewer false answers, paid with coverage.

**General mechanism.** Independent verification with a fresh context: the verifier has no pack of competing passages,
no proposed wording and no sub-question written by the answering model, so it cannot inherit that model's framing. No
words, no corpus knowledge.

**How it differs from the existing check call (`quote_answers`).** That call runs per sub-question, is given the
sub-question the answering model wrote and asks about the subject ("exactly this sub-question, not a similar one about a
related topic, office or process" — same or different subject). F runs once per reply, is given only the user's question
and all sentences of the reply together, and asks whether the answer is in them (sufficiency). The overlap is large on
single-part questions; whether the second view removes anything the first lets through is exactly what is tested.

**Fixed parameters (from principle).**
- When: after all guarantees, only if at least one part is still answered (abstentions and search-hit replies cost nothing).
- Input: the cleaned question (instruction sentences removed, as everywhere), then every shown passage as
  `outline path` + newline + `source sentences`, in the order shown. No model wording.
- Prompt (written once, never revised), user message, no system prompt, temp 0, seed 7, max 4 tokens:

  ```
  Frage: {question}

  Sätze aus den Dokumenten:
  {path 1}
  {sentences 1}
  …

  Steht die Antwort auf die Frage in diesen Sätzen? Hat die Frage mehrere Teile, genügt ein Teil. Antworte nur BEANTWORTET oder NICHT.
  ```
- Only a reply starting with BEANTWORTET passes; anything else, or no reply, is NICHT.
- NICHT: no part counts as answered; the reply is the labelled search hits (or the fallback) exactly as today when
  nothing is confirmed. The call never adds or changes an answer.
- "A part is enough" because a reply may be partial by design (open parts are disclosed in a note).

**One configuration.** No second prompt, no threshold.

**Harm check (30B, paired against today's state; own server 11435, `OLLAMA_NUM_PARALLEL=1`, `LLAMA_ARG_CACHE_RAM=0`).**
Baselines: `r2b-pp-30b`, `r2b-c2-30b`, `r2b-c1-30b` (answer path unchanged since), blind set `n3-b1-30b`, `n3-b2-30b`.
1. 0 new false answers on every set (paraphrases, blind comp_1, blind comp_2, comp_2, comp_1),
2. no correct abstention lost on any set,
3. comp_1: at most 3 correct answers fewer,
4. p95 total ≤ baseline p95 + 0.3 s on every set (experiment rule; the product target stays ≤ 6 s on the target hardware),
5. memory (`ollama ps` total) ≤ 22 GB,
6. deterministic: 20 questions (10 comp_2, 10 comp_1) twice, fresh process each, byte-identical answers.

**Order, fail fast.** paraphrases → blind comp_1 → blind comp_2 → comp_2 → comp_1 → determinism. A failed check 1 or 2
ends the candidate at once. A failed latency check does not stop the three small sets after the paraphrases (so the
effect on false answers is on record), but comp_1 is then not run. Expected cost, stated before any run: one more prompt
evaluation per answered question; the existing check call costs 0.7–1.3 s at p50, so check 4 is at risk.

**Decision.** Pass → code behind the switch, default off, 7B on comp_2, paired holdout command in docs/OWNER_RUNS.md.
Fail → code stays out of the repo, patch in the notes, result here and in docs/AGENT_INDEX.md. No gain is claimed on
these sets. Failure cases are read only after the decision.

## Crash fix (2026-12-14, before any valid run)

The first run (paraphrases, label `n3F-pp-30b`) withheld every answer: 0/32 answered, 0 false. Cause, checked on an
invented example that plainly contains its answer and not on any question of the sets: with "max 4 tokens" the model's
reply is cut to `BEANTWORT` (the word needs 5 tokens, `done_reason: length`), so "a reply starting with BEANTWORTET" could
never occur — the check could only say NICHT. That is a defect of this file's parameter, not a finding about the method.
Fix: max 8 tokens; prompt, pass rule and everything else unchanged. `n3F-pp-30b` is void (stopped during the next set);
the valid runs carry the labels `n3Fb-*`. No result of the void run was used to change anything else.
