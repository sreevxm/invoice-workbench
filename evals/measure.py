"""Turns a list of results into the numbers we publish.

Each result is a dict. The two parts that matter most here are:
    "fault"   the name of the fault, or None if the invoice was healthy
    "status"  what the method decided: "APPROVED" or "NEEDS_REVIEW"
"""


def false_approval_rate(results: list[dict]) -> float | None:
    """SREE WRITES THIS. Of the faulty invoices, what share was approved?

    Return a number from 0 to 1: faulty invoices approved, divided by all faulty invoices.
    - Healthy invoices do not count, on the top or the bottom.
    - If there are no faulty invoices, return None. Nothing was measured, and 0 would
      look like a perfect score.

    Hint: first make a list of only the faulty results, then count the approved ones.
    Run the tests with: .venv/bin/python -m pytest -m sree
    """
    raise NotImplementedError("Sree writes false_approval_rate in evals/measure.py")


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
