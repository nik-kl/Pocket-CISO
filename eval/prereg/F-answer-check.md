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

## Result (2026-12-14) — FAILED on latency, and without any effect; code not in the repo

Valid runs `n3Fb-*`, 30B, paired against the baselines named above:

| set | correct (answerable) | false answers | correct abstentions | p95 total | check said |
|---|---|---|---|---|---|
| paraphrases | 9/32 → 9/32 | 3 → 3 (0 new, 0 fixed) | 8/8 → 8/8 | 6.06 → 6.53 s | 12 × BEANTWORTET, 0 × NICHT |
| blind comp_1 | 14/22 → 14/22 | 2 → 2 (0 new, 0 fixed) | 7/8 → 7/8 | 6.99 → 7.05 s | 16 × BEANTWORTET, 0 × NICHT |
| blind comp_2 | 13/23 → 13/23 | 1 → 1 (0 new, 0 fixed) | 7/7 → 7/7 | 5.66 → 6.04 s | 16 × BEANTWORTET, 0 × NICHT |
| comp_2 | 13/30 → 13/30 | 0 → 0 | 10/10 → 10/10 | 7.10 → 7.64 s | 19 × BEANTWORTET, 1 × NICHT |

Checks 1 and 2 hold everywhere (no new false answer, no abstention lost). Check 4 fails on three of four sets
(+0.47, +0.38, +0.54 s against the allowed +0.3 s; the call costs about 0.4 s at p50). comp_1, determinism and 7B were
not run (protocol). Beyond the rule: the call let all six false answers of these sets through and withheld one reply in
64 — it sees what the existing check call sees and agrees with it. The hypothesis (a second, independent view removes
false answers) is not supported. Patch kept in the session notes (`pocket-ciso-candidate-F-2026-12-14.patch`).
