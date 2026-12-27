-- Money is whole pence. Quantities are whole numbers.
-- STRICT makes SQLite refuse a decimal in an INTEGER column.

CREATE TABLE suppliers (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
) STRICT;

CREATE TABLE orders (
    id          INTEGER PRIMARY KEY,
    order_no    TEXT NOT NULL UNIQUE,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id)
) STRICT;

CREATE TABLE order_lines (
    id               INTEGER PRIMARY KEY,
    order_id         INTEGER NOT NULL REFERENCES orders(id),
    sku              TEXT NOT NULL,
    description      TEXT NOT NULL,
    qty              INTEGER NOT NULL CHECK (qty > 0),
    unit_price_pence INTEGER NOT NULL CHECK (unit_price_pence >= 0)
) STRICT;

CREATE TABLE delivery_lines (
    id           INTEGER PRIMARY KEY,
    order_id     INTEGER NOT NULL REFERENCES orders(id),
    sku          TEXT NOT NULL,
    qty_received INTEGER NOT NULL CHECK (qty_received >= 0)
) STRICT;

-- Most columns may be empty: an invoice we could not fully read must still be
-- stored so a person can review it.
-- supplier_id + invoice_no is deliberately NOT unique: duplicates are stored
-- so they can be flagged.
CREATE TABLE invoices (
    id          INTEGER PRIMARY KEY,
    supplier_id INTEGER REFERENCES suppliers(id),
    invoice_no  TEXT,
    order_no    TEXT,  -- as printed; may not exist in orders
    net_pence   INTEGER,
    vat_pence   INTEGER,
    total_pence INTEGER,
    source_file TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'APPROVED', 'NEEDS_REVIEW', 'REJECTED'))
) STRICT;

CREATE TABLE invoice_lines (
    id               INTEGER PRIMARY KEY,
    invoice_id       INTEGER NOT NULL REFERENCES invoices(id),
    sku              TEXT,
    description      TEXT,
    qty              INTEGER,
    unit_price_pence INTEGER,
    line_total_pence INTEGER
) STRICT;

CREATE TABLE issues (
    id         INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    sku        TEXT,  -- empty when the problem is with the whole invoice
    code       TEXT NOT NULL,
    expected   TEXT,
    actual     TEXT
) STRICT;

CREATE TABLE decisions (
    id         INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    decided_by TEXT NOT NULL,
    outcome    TEXT NOT NULL CHECK (outcome IN ('APPROVED', 'NEEDS_REVIEW', 'REJECTED')),
    note       TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- The decision log only ever grows. The database itself refuses changes.
CREATE TRIGGER decisions_no_update BEFORE UPDATE ON decisions
BEGIN SELECT RAISE(ABORT, 'decisions cannot be edited'); END;

CREATE TRIGGER decisions_no_delete BEFORE DELETE ON decisions
BEGIN SELECT RAISE(ABORT, 'decisions cannot be deleted'); END;
