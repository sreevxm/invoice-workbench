"""All SQL lives here. Values always go in as ? parameters, never joined strings."""

import sqlite3
from pathlib import Path

from src.models import Case, DeliveryLine, Invoice, InvoiceLine, Issue, Order, OrderLine, Paperwork

SCHEMA = Path(__file__).with_name("schema.sql")

# Every supplier + invoice number that appears more than once. Rows with a missing
# supplier or number are left out: those are unreadable, not duplicates.
FIND_DUPLICATES_SQL = """
    SELECT supplier_id, invoice_no, COUNT(*) AS times_seen
    FROM invoices
    WHERE supplier_id IS NOT NULL AND invoice_no IS NOT NULL
    GROUP BY supplier_id, invoice_no
    HAVING COUNT(*) > 1
    ORDER BY supplier_id, invoice_no
"""


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite leaves this off by default
    return conn


def create_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA.read_text())


def get_or_add_supplier(conn: sqlite3.Connection, name: str) -> int:
    conn.execute("INSERT INTO suppliers (name) VALUES (?) ON CONFLICT DO NOTHING", (name,))
    return conn.execute("SELECT id FROM suppliers WHERE name = ?", (name,)).fetchone()["id"]


def add_order(conn: sqlite3.Connection, order: Order, delivery: list[DeliveryLine]) -> int:
    supplier_id = get_or_add_supplier(conn, order.supplier)
    order_id = conn.execute(
        "INSERT INTO orders (order_no, supplier_id) VALUES (?, ?)",
        (order.order_no, supplier_id),
    ).lastrowid
    conn.executemany(
        "INSERT INTO order_lines (order_id, sku, description, qty, unit_price_pence)"
        " VALUES (?, ?, ?, ?, ?)",
        [(order_id, x.sku, x.description, x.qty, x.unit_price_pence) for x in order.lines],
    )
    conn.executemany(
        "INSERT INTO delivery_lines (order_id, sku, qty_received) VALUES (?, ?, ?)",
        [(order_id, x.sku, x.qty_received) for x in delivery],
    )
    return order_id


def add_invoice(conn: sqlite3.Connection, invoice: Invoice, source_file: str) -> int:
    supplier_id = get_or_add_supplier(conn, invoice.supplier) if invoice.supplier else None
    invoice_id = conn.execute(
        "INSERT INTO invoices (supplier_id, invoice_no, order_no, net_pence, vat_pence,"
        " total_pence, source_file) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (supplier_id, invoice.invoice_no, invoice.order_no, invoice.net_pence,
         invoice.vat_pence, invoice.total_pence, source_file),
    ).lastrowid
    conn.executemany(
        "INSERT INTO invoice_lines (invoice_id, sku, description, qty, unit_price_pence,"
        " line_total_pence) VALUES (?, ?, ?, ?, ?, ?)",
        [(invoice_id, x.sku, x.description, x.qty, x.unit_price_pence, x.line_total_pence)
         for x in invoice.lines],
    )
    return invoice_id


def add_case(conn: sqlite3.Connection, case: Case, source_file: str) -> int:
    """Store a whole case. Returns the id of the invoice being tested."""
    if case.order:
        add_order(conn, case.order, case.delivery)
    for earlier in case.earlier_invoices:
        add_invoice(conn, earlier, f"{source_file}#earlier")
    return add_invoice(conn, case.invoice, source_file)


def count_human_decisions(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM decisions WHERE decided_by <> 'system'").fetchone()[0]


def find_duplicate_invoices(conn: sqlite3.Connection) -> list[tuple]:
    return [tuple(row) for row in conn.execute(FIND_DUPLICATES_SQL)]


def pending_invoice_ids(conn: sqlite3.Connection) -> list[int]:
    """Invoices not decided yet, oldest first."""
    rows = conn.execute("SELECT id FROM invoices WHERE status = 'PENDING' ORDER BY id")
    return [row["id"] for row in rows]


def get_status(conn: sqlite3.Connection, invoice_id: int) -> str:
    return conn.execute("SELECT status FROM invoices WHERE id = ?", (invoice_id,)).fetchone()["status"]


def get_paperwork(conn: sqlite3.Connection, invoice_id: int) -> Paperwork:
    row = conn.execute(
        "SELECT i.*, s.name AS supplier FROM invoices i"
        " LEFT JOIN suppliers s ON s.id = i.supplier_id WHERE i.id = ?", (invoice_id,)).fetchone()
    lines = conn.execute(
        "SELECT sku, description, qty, unit_price_pence, line_total_pence"
        " FROM invoice_lines WHERE invoice_id = ? ORDER BY id", (invoice_id,))
    invoice = Invoice(
        supplier=row["supplier"], invoice_no=row["invoice_no"], order_no=row["order_no"],
        lines=[InvoiceLine(**x) for x in lines], net_pence=row["net_pence"],
        vat_pence=row["vat_pence"], total_pence=row["total_pence"])
    order, delivery = _get_order(conn, row["order_no"])

    # "Before" means a lower id. An earlier invoice counts whatever its status,
    # so a corrected copy of a rejected invoice still goes to a person.
    number_seen = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM invoices WHERE supplier_id = ? AND invoice_no = ? AND id < ?)",
        (row["supplier_id"], row["invoice_no"], invoice_id)).fetchone()[0]
    order_billed = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM invoices WHERE order_no = ? AND id < ?)",
        (row["order_no"], invoice_id)).fetchone()[0]
    return Paperwork(invoice=invoice, order=order, delivery=delivery,
                     number_seen_before=bool(number_seen),
                     order_billed_before=order is not None and bool(order_billed))


def _get_order(conn: sqlite3.Connection, order_no: str | None) -> tuple[Order | None, list[DeliveryLine]]:
    row = conn.execute(
        "SELECT o.id, s.name AS supplier FROM orders o JOIN suppliers s ON s.id = o.supplier_id"
        " WHERE o.order_no = ?", (order_no,)).fetchone()
    if row is None:
        return None, []
    lines = conn.execute("SELECT sku, description, qty, unit_price_pence FROM order_lines"
                         " WHERE order_id = ? ORDER BY id", (row["id"],))
    delivery = conn.execute("SELECT sku, qty_received FROM delivery_lines"
                            " WHERE order_id = ? ORDER BY id", (row["id"],))
    order = Order(order_no=order_no, supplier=row["supplier"], lines=[OrderLine(**x) for x in lines])
    return order, [DeliveryLine(**x) for x in delivery]


def save_result(conn: sqlite3.Connection, invoice_id: int, issues: list[Issue],
                decided_by: str, outcome: str) -> None:
    """Save the issues, the new status and the log entry together, or not at all."""
    with conn:
        conn.executemany(
            "INSERT INTO issues (invoice_id, sku, code, expected, actual) VALUES (?, ?, ?, ?, ?)",
            [(invoice_id, x.sku, x.code, x.expected, x.actual) for x in issues])
        conn.execute("UPDATE invoices SET status = ? WHERE id = ?", (outcome, invoice_id))
        conn.execute("INSERT INTO decisions (invoice_id, decided_by, outcome) VALUES (?, ?, ?)",
                     (invoice_id, decided_by, outcome))


def get_issue_codes(conn: sqlite3.Connection, invoice_id: int) -> list[str]:
    """Each kind of problem once, in the order found."""
    rows = conn.execute("SELECT code FROM issues WHERE invoice_id = ? GROUP BY code ORDER BY MIN(id)",
                        (invoice_id,))
    return [row["code"] for row in rows]


def get_review_queue(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Invoices waiting for a person, highest value first. Unknown amounts come last."""
    return conn.execute(
        "SELECT i.id, i.invoice_no, i.net_pence, i.total_pence, s.name AS supplier FROM invoices i"
        " LEFT JOIN suppliers s ON s.id = i.supplier_id WHERE i.status = 'NEEDS_REVIEW'"
        " ORDER BY COALESCE(i.total_pence, i.net_pence) DESC, i.id").fetchall()


def get_issues(conn: sqlite3.Connection, invoice_id: int) -> list[Issue]:
    rows = conn.execute("SELECT code, sku, expected, actual FROM issues WHERE invoice_id = ? ORDER BY id",
                        (invoice_id,))
    return [Issue(**row) for row in rows]


def get_source_file(conn: sqlite3.Connection, invoice_id: int) -> str:
    return conn.execute("SELECT source_file FROM invoices WHERE id = ?", (invoice_id,)).fetchone()["source_file"]


def save_human_decision(conn: sqlite3.Connection, invoice_id: int, outcome: str, note: str) -> bool:
    """Returns False, and saves nothing, if the invoice is no longer waiting for a person."""
    with conn:
        changed = conn.execute("UPDATE invoices SET status = ? WHERE id = ? AND status = 'NEEDS_REVIEW'",
                               (outcome, invoice_id)).rowcount
        if changed:
            conn.execute("INSERT INTO decisions (invoice_id, decided_by, outcome, note) VALUES (?, ?, ?, ?)",
                         (invoice_id, "reviewer", outcome, note or None))
    return bool(changed)
