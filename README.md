# Invoice Reconciliation Workbench

Checks a supplier's invoice against what was ordered and what was delivered.
Clear matches are approved. Anything else goes to a person, with the exact
problem highlighted.

**AI reads. Code decides. A person handles doubt.**

**Status:** Phase 2 of 4 (matching rules). There is no AI reader or review
screen yet. Results: Not measured yet.

## Set up

Needs Python 3.12 or newer. On Mac or Linux:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Build the practice cases and database

```bash
.venv/bin/python -m src.generate
```

This writes 40 cases to `data/dev/`, their answers to `data/dev/answers/`, and
the database to `data/workbench.db`. `case_001` is the main example: ordered for
£480 before VAT, billed for £480 before VAT, but for the wrong items.

## Check all 40 practice cases

```bash
.venv/bin/python -m evals.run
```

## Run the tests

```bash
.venv/bin/python -m pytest
```

All companies and invoices are fictional.
