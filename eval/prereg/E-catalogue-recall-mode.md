# E — catalogue check in recall mode (night order 2, step 7)

**Switch:** `eval/audit_catalog.py --recall` (script only; the answer path of the product is not touched).

**Hypothesis.** In the catalogue check a person verifies every row, so a missed passage costs more than an extra
candidate. Two of the four wrong classifications of the reference run were search misses ("nicht belegt" although
documented), one was a contradiction outside the candidate list.

**General mechanism.** Trade precision for recall where a human reviews: more passages reach the model, and the
contradiction rule looks at every passage the role may see. No words, no corpus knowledge.

**Fixed parameters.**
- Fusion k = 3: per question part the three best dense chunks get pack places right after the selected windows (the
  round-2 variant "pack", pack cap unchanged). k = 3 is the owner's value; it is not searched.
- Contradiction rule over all windows of the role view instead of the 12 candidates; its thresholds unchanged.
- Gate, guarantees, check call: unchanged.

**One configuration.**

**Decision rule.** The 15 requirements of `eval/fixtures/bcm_catalog.jsonl` against comp_2 (30B), every row checked by
hand against the corpus. Reference: 11/15 right; wrong BCM-01, -04, -05 ("nicht belegt" although documented) and BCM-02
("belegt", contradiction missed). Adopt `--recall` only if more than 11 rows are right and no row that was right
becomes wrong. Otherwise the flag does not enter the repo.
