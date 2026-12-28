"""Settings shared by the whole project."""

import os
from pathlib import Path

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "workbench.db"
DEV_DIR = DATA_DIR / "dev"
HELDOUT_DIR = DATA_DIR / "heldout"    # the sealed test, made just before the freeze
FRIEND_DIR = DATA_DIR / "friend"      # invoices written by someone else
DEMO_DIR = DATA_DIR / "demo"          # PDFs to try in the app
UPLOAD_DIR = DATA_DIR / "uploads"
READINGS_DIR = DATA_DIR / "readings"  # saved AI readings, so nothing is paid for twice

DEV_SEED = 2026  # the same seed always makes the same practice cases
SEALED_SEED = 7319  # do not run this one before the freeze; tests use other seeds
VAT_PERCENT = 20

# Settings in .env are used unless the terminal already sets them.
if (ROOT / ".env").exists():
    for _line in (ROOT / ".env").read_text().splitlines():
        _name, _, _value = _line.partition("=")
        if _value.strip() and not _name.lstrip().startswith("#"):
            os.environ.setdefault(_name.strip(), _value.strip())

# "practice" costs nothing and only knows our own made-up PDFs.
# "claude" reads any PDF, and every new PDF is a paid API call.
READER = os.environ.get("INVOICE_READER", "practice")
MODEL_NAME = "claude-opus-5-6"
MAX_OUTPUT_TOKENS = 4_000  # a cost limit; a reading that is cut off goes to review
# US dollars per million tokens for MODEL_NAME, checked 27 December 2026 at
# https://platform.claude.com/docs/en/about-claude/pricing
PRICE_IN, PRICE_OUT = 4.00, 20.00
MAX_PDF_CHARACTERS = 50_000  # a cost limit; a normal invoice is under 3,000
