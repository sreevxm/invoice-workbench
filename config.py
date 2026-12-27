"""Settings shared by the whole project."""

from pathlib import Path

ROOT = Path(__file__).parent
DB_PATH = ROOT / "data" / "workbench.db"
DEV_DIR = ROOT / "data" / "dev"

DEV_SEED = 2026  # the same seed always makes the same practice cases
VAT_PERCENT = 20
