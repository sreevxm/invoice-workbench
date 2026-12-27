import sqlite3

import pytest
from pydantic import ValidationError

from src import db
from src.models import Invoice, InvoiceLine


@pytest.fixture
def conn():
    conn = db.connect(":memory:")
    db.create_tables(conn)
    yield conn
    conn.close()


def invoice(supplier="Northgate Supplies", invoice_no="INV-1"):
    return Invoice(supplier=supplier, invoice_no=invoice_no, order_no="PO-1", lines=[],
                   net_pence=48000, vat_pence=9600, total_pence=57600)


def test_duplicate_invoices_can_be_stored(conn):
    assert db.add_invoice(conn, invoice(), "a") != db.add_invoice(conn, invoice(), "b")


def test_database_refuses_decimal_money(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO invoices (source_file, net_pence) VALUES ('a', 40.5)")


def test_model_refuses_decimal_money():
    with pytest.raises(ValidationError):
        InvoiceLine(sku="A", description="A", qty=1, unit_price_pence=40.0, line_total_pence=40)


@pytest.mark.parametrize("sql", ["UPDATE decisions SET outcome = 'REJECTED'",
                                 "DELETE FROM decisions"])
def test_decisions_cannot_be_changed(conn, sql):
    invoice_id = db.add_invoice(conn, invoice(), "a")
    conn.execute("INSERT INTO decisions (invoice_id, decided_by, outcome) VALUES (?, ?, ?)",
                 (invoice_id, "system", "APPROVED"))
    with pytest.raises(sqlite3.IntegrityError, match="cannot be"):
        conn.execute(sql)


def test_text_from_an_invoice_is_never_run_as_sql(conn):
    nasty = "x'); DROP TABLE invoices; --"
    db.add_invoice(conn, invoice(invoice_no=nasty), "a")
    assert conn.execute("SELECT invoice_no FROM invoices").fetchone()[0] == nasty


@pytest.mark.sree
def test_duplicate_query_finds_repeats(conn):
    for number in ["INV-2", "INV-1", "INV-1", "INV-3", "INV-3", "INV-3"]:
        db.add_invoice(conn, invoice(invoice_no=number), "a")
    assert db.find_duplicate_invoices(conn) == [(1, "INV-1", 2), (1, "INV-3", 3)]


@pytest.mark.sree
def test_duplicate_query_allows_same_number_from_two_suppliers(conn):
    db.add_invoice(conn, invoice(supplier="Northgate Supplies"), "a")
    db.add_invoice(conn, invoice(supplier="Fenwick Tools"), "b")
    assert db.find_duplicate_invoices(conn) == []


@pytest.mark.sree
def test_duplicate_query_ignores_missing_values(conn):
    for _ in range(2):
        db.add_invoice(conn, invoice(invoice_no=None), "a")
        db.add_invoice(conn, invoice(supplier=None), "b")
    assert db.find_duplicate_invoices(conn) == []
