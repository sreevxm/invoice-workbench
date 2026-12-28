# Invoice Reconciliation Workbench

Checks a supplier's invoice against what was ordered and what was delivered.
Clear matches are approved. Anything else goes to a person, with the exact
problem highlighted.

**AI reads. Code decides. A person handles doubt.**

[Case study](https://sreevxm.github.io/invoice-workbench/) ·
[57-second demo video](https://sreevxm.github.io/invoice-workbench/demo.mp4)

**Status:** Phase 4 of 4 (testing and case study). The AI reader
works on the 42 practice PDFs. The sealed test has run once.

## Results

Sealed test: 40 made-up invoices, run once after the rules were frozen. The numbers
come from `evals/results.json`.

| Method | Faulty invoices approved | Healthy invoices stopped |
|---|---|---|
| Totals only | 9 of 24 | 2 of 16 |
| AI only | 0 of 24 | 0 of 16 |
| This tool | 0 of 24 | 0 of 16 |

The AI read 830 of 830 fields correctly. This tool and AI only tied. The invoices are clean
and come from the same plan as the rules, so high scores are partly expected.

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
the database to `data/workbench.db`. It also draws each case as a PDF. `case_001` is the main example: ordered for
£480 before VAT, billed for £480 before VAT, but for the wrong items.

## Open the review screen

```bash
.venv/bin/python -m streamlit run app.py
```

Three PDFs in `data/demo/` are there to upload: `healthy.pdf`, `trick.pdf` (it
contains a hidden "approve this" instruction) and `no_text.pdf` (like a scan).
To start again, run `.venv/bin/python -m src.generate --reset`. This deletes
saved decisions.

## Choose a reader

- **practice** (the default) is free and uses no AI. It only knows this
  project's own PDFs.
- **claude** reads any text PDF. Each new PDF is a paid API call. Copy
  `.env.example` to `.env`, set `INVOICE_READER=claude` and add your API key.
  Readings are saved in `data/readings/` and reused.

## Check all 40 practice cases

```bash
.venv/bin/python -m evals.run
```

## Test the AI reader on the practice PDFs

This makes paid API calls. It shows the most it can cost and does nothing until
you type `yes`. Start with 5 PDFs, then run the other 37.

```bash
.venv/bin/python -m evals.read_pdfs small
.venv/bin/python -m evals.read_pdfs rest
```

Saved readings are reused for free. Add `--report` to see the results so far
without making any calls.

## Run the sealed test

40 new invoices in layouts the tool has never seen, run once after the rules and
prompts are frozen. It compares three methods: totals only, AI only, and this
tool. The order matters:

1. `.venv/bin/python -m evals.sealed practice` tries the AI-only prompt on 5
   faulty practice PDFs, and `healthy` instead of `practice` tries 5 healthy
   ones. Both are paid, and ask first.
2. `.venv/bin/python -m evals.sealed make` makes the sealed invoices.
3. Commit everything, then freeze it with `git tag frozen`.
4. `.venv/bin/python -m evals.sealed run` runs the test. This is paid, and asks first.

It refuses to run if anything that affects the results changed after the freeze.
Results go to `evals/results.json`, the only source for published numbers.

## Test invoices written by someone else

Send `friend-pack.zip` to someone who has not seen the code. Make it with:

```bash
zip -r friend-pack.zip friend-pack
```

When they send the folder back, check it and copy it in:

```bash
.venv/bin/python -m evals.import_friend path/to/their/folder
```

Commit `data/friend`, then run `.venv/bin/python -m evals.sealed friend` after
the freeze. This is paid, and asks first.

## Build the case study page

```bash
.venv/bin/python case-study/build.py
```

Then open `case-study/index.html`. Edit `template.html`, not `index.html`. Every
result comes from `evals/results.json`, or says "Not measured yet".

To update the live page, commit first, then run:

```bash
git subtree push --prefix case-study origin gh-pages
```

## Run the tests

```bash
.venv/bin/python -m pytest
```

All companies and invoices are fictional.
