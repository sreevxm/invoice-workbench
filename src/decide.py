"""Approve, or send to a person. Only an invoice with no issues at all is approved."""

import sqlite3

from src import db, matching, verify
from src.models import Issue, Paperwork

CHECKS = [verify.check_readable, verify.check_sums, matching.check_history,
          matching.check_order, matching.check_prices, matching.check_quantities]


def failed(where: str, error: Exception) -> Issue:
    return Issue(code="CHECK_FAILED", expected=where, actual=f"{type(error).__name__}: {error}")


def run_checks(papers: Paperwork) -> list[Issue]:
    """Run every check, even after one finds a problem or crashes."""
    issues = []
    for check in CHECKS:
        try:
            issues += check(papers)
        except Exception as error:  # a crash must lead to review, never approval
            issues.append(failed(check.__name__, error))
    return issues


def process_invoice(conn: sqlite3.Connection, invoice_id: int, reading_issues: list[Issue] = ()) -> str:
    """Check one waiting invoice, save the result, and return the outcome.

    reading_issues are problems already found while reading the PDF.
    """
    status = db.get_status(conn, invoice_id)
    if status != "PENDING":
        raise ValueError(f"Invoice {invoice_id} is already {status}")
    try:
        issues = [*reading_issues, *run_checks(db.get_paperwork(conn, invoice_id))]
    except Exception as error:
        issues = [*reading_issues, failed("loading the paperwork", error)]
    outcome = "NEEDS_REVIEW" if issues else "APPROVED"
    db.save_result(conn, invoice_id, issues, decided_by="system", outcome=outcome)
    return outcome


def record_review(conn: sqlite3.Connection, invoice_id: int, outcome: str, note: str) -> None:
    """Save a person's decision. Approving despite a problem needs a reason."""
    note = note.strip()
    if outcome not in ("APPROVED", "REJECTED"):
        raise ValueError(f"A person can approve or reject, not {outcome}")
    if outcome == "APPROVED" and not note:
        raise ValueError("Add a note to say why you are approving this invoice.")
    if not db.save_human_decision(conn, invoice_id, outcome, note):
        raise ValueError("This invoice is no longer waiting for review.")
