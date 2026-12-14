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

## Result (2026-12-14) — not adopted, `--recall` not in the repo

15 requirements against comp_2, 30B, every row read against the corpus: 8 belegt · 0 widersprüchlich · 7 nicht belegt
(reference 7 · 0 · 8).
- BCM-05 "nicht belegt" → "belegt" with the right passages (Backup-Konzept §3: quarterly sample restore, yearly full
  test): now right.
- BCM-01 and BCM-04 still "nicht belegt" although documented; BCM-02 still "belegt" with RTO 8 h, the contradiction
  (4 Stunden in the Notfallplan) is not found even over all windows of the role view.
- BCM-15 was right and is now wrong in content: the answer says the Kundenservice communicates "mit Kunden und Presse",
  the quoted sentence covers customers only; the passage on press (Unternehmenskommunikation) is no longer cited.
- BCM-03: same evidence, answer sentence worded worse ("ein Stundendatenverlust"); the other rows are unchanged.

11/15 right before, 11/15 after, and a row that was right became wrong → rule not met. More passages in the pack gave
the model one more chance to merge two parts of a question into one sentence.
