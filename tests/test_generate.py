from collections import Counter

import pytest

import config
from src import db
from src.generate import build_cases, build_database, write_cases
from src.verify import vat_on


@pytest.fixture(scope="module")
def cases():
    return build_cases(config.DEV_SEED)


def test_same_seed_gives_same_cases(cases):
    assert build_cases(config.DEV_SEED) == cases


def test_saved_files_match_the_generator(cases, tmp_path):
    write_cases(cases, tmp_path)
    fresh = {p.relative_to(tmp_path): p.read_text() for p in tmp_path.rglob("*.json")}
    saved = {p.relative_to(config.DEV_DIR): p.read_text() for p in config.DEV_DIR.rglob("*.json")}
    assert fresh == saved


def test_mix_is_16_healthy_and_3_of_each_fault(cases):
    counts = Counter(answer.fault for _, answer in cases)
    assert counts.pop(None) == 16
    assert len(counts) == 8 and set(counts.values()) == {3}


def test_main_example_totals_match_but_quantities_do_not(cases):
    case, answer = cases[0]
    assert case.invoice.net_pence == 48000
    assert sum(x.qty * x.unit_price_pence for x in case.order.lines) == 48000
    assert [(x.sku, x.qty, x.unit_price_pence) for x in case.order.lines] == [("A", 6, 4000), ("B", 3, 8000)]
    assert [(x.sku, x.qty_received) for x in case.delivery] == [("A", 6), ("B", 3)]
    assert [(x.sku, x.qty, x.unit_price_pence) for x in case.invoice.lines] == [("A", 4, 4000), ("B", 4, 8000)]
    assert answer.expected_codes == ["OVER_ORDERED", "OVER_DELIVERED"]


def test_every_same_total_case_really_has_the_same_total(cases):
    for case, answer in cases:
        if answer.fault == "same_total_wrong_items":
            assert case.invoice.net_pence == sum(x.qty * x.unit_price_pence for x in case.order.lines)


def test_only_bad_sums_cases_have_bad_sums(cases):
    for case, answer in cases:
        inv = case.invoice
        good = (all(x.line_total_pence == x.qty * x.unit_price_pence for x in inv.lines)
                and inv.net_pence == sum(x.line_total_pence for x in inv.lines)
                and abs(inv.vat_pence - vat_on(inv.net_pence)) <= 1
                and inv.total_pence == inv.net_pence + inv.vat_pence)
        assert good == (answer.fault != "bad_sums"), case.case_id


def test_database_holds_every_case(cases, tmp_path):
    write_cases(cases, tmp_path)
    path = tmp_path / "test.db"
    assert build_database(tmp_path, path) == 40
    conn = db.connect(path)
    # 40 invoices under test, plus the 3 earlier copies in the duplicate cases.
    assert db.pending_invoice_ids(conn) == [] and len(db.get_review_queue(conn)) == 24
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 43
    # 37 orders from the cases, plus 2 for the demo PDFs.
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 39
    conn.close()


def test_rebuild_will_not_silently_delete_decisions(cases, tmp_path):
    write_cases(cases, tmp_path)
    path = tmp_path / "test.db"
    build_database(tmp_path, path)
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO decisions (invoice_id, decided_by, outcome) VALUES (1, 'Sree', 'REJECTED')")
    conn.close()
    with pytest.raises(SystemExit, match="saved decision"):
        build_database(tmp_path, path)
    assert build_database(tmp_path, path, reset=True) == 40
