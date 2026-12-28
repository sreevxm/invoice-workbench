"""Takes one uploaded PDF from file to first decision."""

import hashlib
import sqlite3

import config
from src import db, decide, reader, verify
from src.models import Invoice, Issue, Reading

NOTHING_READ = Invoice(supplier=None, invoice_no=None, order_no=None, lines=[],
                       net_pence=None, vat_pence=None, total_pence=None)


def ingest_pdf(conn: sqlite3.Connection, pdf: bytes) -> int:
    """Read, check and save one PDF. Returns the new invoice's id.

    Raises ReaderUnavailable, and saves nothing, if the reader is not working.
    """
    unreadable = None
    try:
        text = reader.extract_text(pdf)
        reading = reader.read(pdf, text)
    except reader.UnreadablePdf as error:
        unreadable = Issue(code="UNREADABLE", expected="pdf", actual=str(error))

    # Named after its contents, because an uploaded file name cannot be trusted.
    name = f"{hashlib.sha256(pdf).hexdigest()}.pdf"
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (config.UPLOAD_DIR / name).write_bytes(pdf)
    source_file = f"uploads/{name}"

    if unreadable:  # nothing to compare, so one clear reason is enough
        invoice_id = db.add_invoice(conn, NOTHING_READ, source_file)
        db.save_result(conn, invoice_id, [unreadable], decided_by="system", outcome="NEEDS_REVIEW")
        return invoice_id

    return decide_reading(conn, reading, text, source_file)


def decide_reading(conn: sqlite3.Connection, reading: Reading, text: str, source_file: str) -> int:
    """Check and save one reading. Returns the new invoice's id."""
    try:
        issues = verify.check_against_text(reading, text)
    except Exception as error:
        issues = [decide.failed("check_against_text", error)]
    invoice_id = db.add_invoice(conn, reader.to_invoice(reading), source_file)
    decide.process_invoice(conn, invoice_id, issues)
    return invoice_id
