# Results of the run

One folder for each milestone, with the receipts of the last step on the cluster:

| File | Content |
|---|---|
| `LongCertified.lean` | The Lean file with the two theorems |
| `finish.txt` | Output of `./run finish YEAR --compact`, which checks all records through that year, joins the stages and compiles the theorem |
| `audit.txt` | Output of `./run audit YEAR --compact`, which repeats these checks and the import |
| `record.json` | Digests of the Lean file, of the compiled theorem and of Lean's list of assumptions |

The two outputs differ only in the time for the import and in the order of the stages. From 100,000 years on, `finish` ran through
[`conclude.py`](../conclude.py), which checks the stages side by side. `audit.txt` is always from the unchanged `./run audit` of the kit.
It is missing for 750,000 and 1,000,000 years as long as that run on one core has not ended; the audit by `conclude.py` passed for both.
The compiled theorem and the list of assumptions, about 24 MB for 50,000 years, 90 MB for 100,000 and 905 MB for 1,000,000,
are not in the repository, and neither are the records of the single tasks (97 GB). These receipts alone therefore do not let a reader check the theorem.

| Years | Steps | Assumptions of `LongCertified.epoch` and of `LongCertified.nearby`, as listed by `#print axioms` |
|---:|---:|---|
| 50,000 | 6,469,630 | `propext`, `Classical.choice`, `Quot.sound`, and 50,000 of `native_decide`, one for each year |
| 100,000 | 12,921,502 | the same three, and 100,000 of `native_decide`, one for each year |
| 250,000 | 32,163,699 | the same three, and 250,000 of `native_decide`, one for each year |
| 500,000 | 64,163,699 | the same three, and 500,000 of `native_decide`, one for each year |
| 750,000 | 96,175,677 | the same three, and 750,000 of `native_decide`, one for each year |
| 1,000,000 | 128,455,600 | the same three, and 1,000,000 of `native_decide`, one for each year |
