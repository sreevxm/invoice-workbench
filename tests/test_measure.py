import pytest

from evals import measure


def result(fault, status, codes=None, expected=()):
    return {"fault": fault, "status": status, "codes": codes, "expected_codes": list(expected)}


@pytest.mark.sree
@pytest.mark.parametrize("results, rate", [
    ([result("wrong_price", "APPROVED")], 1),
    ([result("wrong_price", "NEEDS_REVIEW")], 0),
    ([result("wrong_price", "APPROVED")] + [result("bad_sums", "NEEDS_REVIEW")] * 3, 0.25),
    # Healthy invoices never count, whether they were approved or not.
    ([result("wrong_price", "APPROVED"), result("bad_sums", "NEEDS_REVIEW"),
      result(None, "APPROVED"), result(None, "NEEDS_REVIEW")], 0.5),
])
def test_false_approval_rate(results, rate):
    assert measure.false_approval_rate(results) == rate


@pytest.mark.sree
@pytest.mark.parametrize("results", [[], [result(None, "APPROVED")]])
def test_false_approval_rate_is_none_when_nothing_was_faulty(results):
    assert measure.false_approval_rate(results) is None


def test_other_counts(monkeypatch):
    monkeypatch.setattr(measure, "false_approval_rate", lambda results: "not tested here")
    m = measure.measure([
        result(None, "APPROVED", []), result(None, "NEEDS_REVIEW", ["PRICE_DIFF"]),
        result("wrong_price", "NEEDS_REVIEW", ["PRICE_DIFF", "BAD_SUMS"], ["PRICE_DIFF"]),
        result("wrong_price", "NEEDS_REVIEW", ["BAD_SUMS"], ["PRICE_DIFF"]),
        result("bad_sums", "APPROVED", [], ["BAD_SUMS"])])
    assert (m["false_approvals"], m["faulty"], m["false_alarms"], m["healthy"]) == (1, 3, 1, 2)
    assert m["right_reason"] == 1


def test_no_right_reason_for_methods_that_give_no_codes(monkeypatch):
    monkeypatch.setattr(measure, "false_approval_rate", lambda results: 0)
    assert measure.measure([result("bad_sums", "NEEDS_REVIEW")])["right_reason"] is None
