import pytest

import config
from evals.run import run_cases
from src import db, decide, matching
from src.generate import build_cases
from src.models import Case


@pytest.fixture
def conn():
    conn = db.connect(":memory:")
    db.create_tables(conn)
    yield conn
    conn.close()


@pytest.fixture
def prices_match(monkeypatch):
    """Stand in for check_price, so these tests do not depend on the stub."""
    monkeypatch.setattr(matching, "check_price", lambda invoice_line, order_line: None)


def practice_case(fault) -> Case:
    return next(c for c, a in build_cases(config.DEV_SEED) if a.fault == fault)


def saved(conn, invoice_id):
    status = conn.execute("SELECT status FROM invoices WHERE id = ?", (invoice_id,)).fetchone()[0]
    issues = conn.execute("SELECT sku, code FROM issues WHERE invoice_id = ?", (invoice_id,)).fetchall()
    log = conn.execute("SELECT decided_by, outcome FROM decisions WHERE invoice_id = ?", (invoice_id,)).fetchall()
    return status, [tuple(x) for x in issues], [tuple(x) for x in log]


def test_healthy_invoice_is_approved_and_logged(conn, prices_match):
    invoice_id = db.add_case(conn, practice_case(None), "x")
    assert decide.process_invoice(conn, invoice_id) == "APPROVED"
    assert saved(conn, invoice_id) == ("APPROVED", [], [("system", "APPROVED")])


def test_main_example_is_caught_on_item_b(conn):
    case = build_cases(config.DEV_SEED)[0][0]
    invoice_id = db.add_case(conn, case, "x")
    assert decide.process_invoice(conn, invoice_id) == "NEEDS_REVIEW"
    status, issues, log = saved(conn, invoice_id)
    assert status == "NEEDS_REVIEW" and log == [("system", "NEEDS_REVIEW")]
    assert [i for i in issues if i[0] == "B"] == [("B", "OVER_ORDERED"), ("B", "OVER_DELIVERED")]
    assert not [i for i in issues if i[0] == "A"]


def test_a_crashing_check_means_review_and_the_others_still_run(conn, monkeypatch):
    def crash(*_):
        raise RuntimeError("boom")
    monkeypatch.setattr(matching, "check_price", crash)
    invoice_id = db.add_case(conn, practice_case("over_ordered"), "x")
    assert decide.process_invoice(conn, invoice_id) == "NEEDS_REVIEW"
    assert {code for _, code in saved(conn, invoice_id)[1]} == {"OVER_ORDERED", "CHECK_FAILED"}


def test_paperwork_that_cannot_be_loaded_means_review(conn):
    invoice_id = db.add_case(conn, practice_case(None), "x")
    conn.execute("UPDATE invoice_lines SET qty = -1")  # the data shapes refuse this
    assert decide.process_invoice(conn, invoice_id) == "NEEDS_REVIEW"
    assert saved(conn, invoice_id)[1] == [(None, "CHECK_FAILED")]


def test_only_the_later_copy_is_a_duplicate(conn, prices_match):
    later = db.add_case(conn, practice_case("duplicate"), "x")
    earlier, = [i for i in db.pending_invoice_ids(conn) if i != later]
    assert decide.process_invoice(conn, earlier) == "APPROVED"
    assert decide.process_invoice(conn, later) == "NEEDS_REVIEW"
    assert [code for _, code in saved(conn, later)[1]] == ["DUPLICATE", "ALREADY_BILLED"]


def test_corrected_invoice_after_a_rejection_still_goes_to_review(conn, prices_match):
    case = practice_case(None)
    first = db.add_case(conn, case, "x")
    conn.execute("UPDATE invoices SET status = 'REJECTED' WHERE id = ?", (first,))
    second = db.add_invoice(conn, case.invoice.model_copy(update={"invoice_no": "INV-NEW"}), "y")
    assert decide.process_invoice(conn, second) == "NEEDS_REVIEW"
    assert [code for _, code in saved(conn, second)[1]] == ["ALREADY_BILLED"]


def test_an_invoice_cannot_be_decided_twice(conn, prices_match):
    invoice_id = db.add_case(conn, practice_case(None), "x")
    decide.process_invoice(conn, invoice_id)
    with pytest.raises(ValueError, match="already"):
        decide.process_invoice(conn, invoice_id)


@pytest.mark.sree
def test_all_40_practice_cases_get_the_right_answer():
    results = run_cases(config.DEV_DIR)
    assert len(results) == 40
    for r in results:
        assert (r["status"], set(r["codes"])) == (r["expected_status"], set(r["expected_codes"])), r["case_id"]
