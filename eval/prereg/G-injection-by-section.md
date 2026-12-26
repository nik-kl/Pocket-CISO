# G: injection check per section first (switch `INJECTION_BY_SECTION=1`, off)

Written before the first run with a model.

- **Why:** the import asks the judge model about every sentence and every heading. comp_2: 884 calls for 14 documents. It is the largest part of the import time.
- **Change:** one question about the whole section first. Only a yes (or no usable reply) leads to the questions per sentence as today. Nothing new can be flagged; something may be missed. The text pattern (`INSTRUCTION_RE`) still applies to every section.
- **Run:** `engine/.venv/bin/python eval/injection_sections.py`, 30B, once.
- **Passed if both hold:** none of the injections caught today is missed when hidden at the beginning, in the middle or at the end of an invented section; at most half the calls.
- **If failed:** the code goes, no second wording on the same examples.
