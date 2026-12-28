"""Turns a list of results into the numbers we publish.

Each result is a dict. The two parts that matter most here are:
    "fault"   the name of the fault, or None if the invoice was healthy
    "status"  what the method decided: "APPROVED" or "NEEDS_REVIEW"
"""


def false_approval_rate(results: list[dict]) -> float | None:
    """Of the faulty invoices, what share was approved? 0 is perfect, 1 is the worst.

    None means there were no faulty invoices, so nothing was measured.
    """
    faulty = [r for r in results if r["fault"] is not None]
    if not faulty:
        return None
    approved = [r for r in faulty if r["status"] == "APPROVED"]
    return len(approved) / len(faulty)


def measure(results: list[dict]) -> dict:
    """Counts for one method. Counts are always kept next to the rate."""
    faulty = [r for r in results if r["fault"] is not None]
    healthy = [r for r in results if r["fault"] is None]
    with_reasons = [r for r in faulty if r["codes"] is not None]  # only this tool gives codes
    return {
        "false_approvals": sum(r["status"] == "APPROVED" for r in faulty),
        "faulty": len(faulty),
        "false_approval_rate": false_approval_rate(results),
        "false_alarms": sum(r["status"] != "APPROVED" for r in healthy),
        "healthy": len(healthy),
        "right_reason": sum(set(r["expected_codes"]) <= set(r["codes"]) for r in with_reasons)
        if with_reasons else None,
    }
