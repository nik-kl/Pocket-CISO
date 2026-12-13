# Pre-registrations

One file per experiment, committed BEFORE its first run. After that commit the file only gets a "Result" section appended
(and, if a real crash bug had to be fixed, a "Crash fix" note). No parameter search, no second configuration of the same idea.

Shared protocol (night order 2, 2026-12-14):

- **Baseline:** engine at HEAD with every switch off, labels `r2b-pp-30b`, `r2b-c2-30b`, `r2b-c1-30b`, `r2b-c2-7b`
  (own server on 11435, `OLLAMA_NUM_PARALLEL=1`, `LLAMA_ARG_CACHE_RAM=0`).
- **Known sets are a harm check only** (comp_1 244 questions, comp_2 40, paraphrases 40, 15 catalogue requirements). No gain is
  claimed on them. A candidate passes when, paired against the baseline:
  1. 0 new false answers on every set (30B: paraphrases, comp_2, comp_1; 7B: comp_2),
  2. correct abstentions unchanged on every set,
  3. catalogue check on comp_2: no requirement classified worse than in the hand-checked reference run,
  4. memory: `ollama ps` total ≤ 22 GB,
  5. latency: p95 ≤ 6 s. **Reading fixed here, before any run:** the baseline itself is above 6 s without the prompt cache
     (p95 total 6.1 s paraphrases, 7.1 s comp_2, 7.7 s comp_1). The absolute value is reported as is; a candidate counts
     as "latency not harmed" when its p95 total is at most the baseline's p95 + 0.3 s on every set. Both numbers go into
     the report; the owner decides.
- **Order of runs, fail fast:** pack recall without the answer call (where the candidate changes the pack) → paraphrases
  30B → comp_2 30B → comp_1 30B → comp_2 7B → catalogue. The first failed check ends the candidate; later runs are skipped.
  Pack-recall stop rule: first-fact-in-pack lower than the baseline by more than 2 questions on any set.
- **Pass:** the code goes into the repo behind its switch, default off, and docs/OWNER_RUNS.md gets a paired holdout
  command. **Fail:** the code never enters the repo; the result is appended here and in docs/AGENT_INDEX.md.
- Failure cases are not read one by one to design or repair an experiment; single cases are looked at only after the
  decision, for the record.
