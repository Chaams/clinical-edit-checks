# clinical-edit-checks

Edit checks for clinical data capture. Describe a form in YAML, give it a CSV export, get the list of queries to send
back to the site, and an audit trail that shows if someone changed it.

| Check | Example it catches |
|---|---|
| Type, required, pattern, allowed values | `12O` typed with the letter O, `31/01/2026` instead of `2026-01-31` |
| Limits and dates in the future | systolic pressure at `1200` |
| Rules between two fields | a visit dated before the consent, diastolic above systolic |
| Duplicates on the form key | the same subject and visit entered twice |

```bash
pip install -r requirements.txt
python checks.py review examples/vitals.csv --study examples/study.yaml --today 2026-06-01
python checks.py verify audit.jsonl
```

Exit codes: `0` clean, `1` queries raised, `2` the review cannot be trusted (missing column, unknown field in a rule,
altered audit trail). A wrong study definition never gives a clean result.

## How it is tested
`examples/vitals.csv` holds 121 synthetic records with 11 errors planted in known cells (`planted_errors.csv`).
The test fails if one is missed, and also if one extra query is raised. These are the errors I thought of:
11 out of 11 does not predict the detection rate on real data.

## Audit trail
Each review logs the SHA-256 of the data and of the study definition, chained to the previous entry.
Editing or deleting a line in the middle breaks the chain.

## Known limits
- Synthetic data only, no patient data. Never used in a real study.
- Not a validated system: no electronic signature, no user accounts, no claim of 21 CFR Part 11 or GCP compliance.
- The chain does not detect entries removed from the end, nor a file rewritten from scratch. That needs an external anchor.
- One form per file.

`pytest` runs the tests.
