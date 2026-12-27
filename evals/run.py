"""Runs the practice cases and compares each result with its answer file.

    python -m evals.run

Uses a temporary database in memory, so it never touches data/workbench.db.
Phase 4 adds the sealed test and results.json. Nothing here is for publishing.
"""

from pathlib import Path

import config
from src import db, decide
from src.models import Answer, Case


def run_cases(folder: Path) -> list[dict]:
    conn = db.connect(":memory:")
    db.create_tables(conn)
    ids = {}
    for file in sorted(folder.glob("case_*.json")):
        ids[file.name] = db.add_case(conn, Case.model_validate_json(file.read_text()), file.name)
    for invoice_id in db.pending_invoice_ids(conn):  # oldest first, as they would arrive
        decide.process_invoice(conn, invoice_id)

    results = []
    for name, invoice_id in ids.items():
        answer = Answer.model_validate_json((folder / "answers" / name).read_text())
        results.append({
            "case_id": answer.case_id,
            "fault": answer.fault,
            "status": db.get_status(conn, invoice_id),
            "codes": db.get_issue_codes(conn, invoice_id),
            "expected_status": answer.expected_status,
            "expected_codes": answer.expected_codes,
        })
    conn.close()
    return results


def main() -> None:
    results = run_cases(config.DEV_DIR)
    for r in results:
        right = r["status"] == r["expected_status"] and set(r["codes"]) == set(r["expected_codes"])
        print(f"{'ok   ' if right else 'WRONG'} {r['case_id']}  {r['fault'] or 'healthy':<23}"
              f"{r['status']:<13} {', '.join(r['codes'])}")

    healthy = [r for r in results if r["fault"] is None]
    faulty = [r for r in results if r["fault"] is not None]
    approved = sum(r["status"] == "APPROVED" for r in faulty)
    alarms = sum(r["status"] != "APPROVED" for r in healthy)
    reasons = sum(set(r["expected_codes"]) <= set(r["codes"]) for r in faulty)
    print("\nPractice cases only")
    print(f"False approvals: {approved} of {len(faulty)}")
    print(f"False alarms:    {alarms} of {len(healthy)}")
    print(f"Right reason:    {reasons} of {len(faulty)}")
    crashed = sum("CHECK_FAILED" in r["codes"] for r in results)
    if crashed:
        print(f"\n{crashed} invoices went to review because a check crashed or is not written yet.")


if __name__ == "__main__":
    main()
