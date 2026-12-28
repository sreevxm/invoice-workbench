"""Makes the practice cases and their PDFs, and builds the database from them.

    python -m src.generate            make the cases, build the database
    python -m src.generate --reset    same, even if saved decisions would be lost

Each case starts as a healthy order, delivery and invoice. A fault function then
breaks exactly one thing, so we always know the right answer.
"""

import random
import sys
from pathlib import Path

import config
from src import db, decide, pdfs
from src.models import Answer, Case, DeliveryLine, Invoice, InvoiceLine, Order, OrderLine
from src.verify import vat_on

SUPPLIERS = ["Northgate Supplies", "Harbour Paper Co", "Fenwick Tools", "Larkhill Catering",
             "Brightwell Office", "Mossley Packaging"]
PRODUCTS = [("PAP-A4", "A4 paper, box"), ("INK-BK", "Black ink cartridge"),
            ("CHR-01", "Desk chair"), ("LMP-02", "Desk lamp"), ("BOX-M", "Medium carton, pack"),
            ("TAP-48", "Packing tape, 48mm"), ("GLV-L", "Work gloves, large"),
            ("DRL-10", "Drill bit set"), ("CUP-12", "Paper cups, sleeve"),
            ("CLN-5L", "Floor cleaner, 5 litre"), ("BIN-30", "Waste bin, 30 litre"),
            ("FLD-A4", "Folder, A4")]


def bill(sku: str, description: str, qty: int, price: int) -> InvoiceLine:
    return InvoiceLine(sku=sku, description=description, qty=qty, unit_price_pence=price,
                       line_total_pence=qty * price)


def add_up(invoice: Invoice) -> None:
    """Recalculate every sum, so a changed line does not also break the totals."""
    for line in invoice.lines:
        line.line_total_pence = line.qty * line.unit_price_pence
    invoice.net_pence = sum(line.line_total_pence for line in invoice.lines)
    invoice.vat_pence = vat_on(invoice.net_pence)
    invoice.total_pence = invoice.net_pence + invoice.vat_pence


def make_case(supplier: str, order_no: str, invoice_no: str, items: list[tuple]) -> Case:
    """A healthy case. Each item is (sku, description, qty, unit_price_pence)."""
    invoice = Invoice(supplier=supplier, invoice_no=invoice_no, order_no=order_no,
                      lines=[bill(*item) for item in items],
                      net_pence=0, vat_pence=0, total_pence=0)
    add_up(invoice)
    return Case(
        case_id="",
        order=Order(order_no=order_no, supplier=supplier, lines=[
            OrderLine(sku=s, description=d, qty=q, unit_price_pence=p) for s, d, q, p in items]),
        delivery=[DeliveryLine(sku=s, qty_received=q) for s, _, q, _ in items],
        earlier_invoices=[],
        invoice=invoice,
    )


# --- Healthy variations: unusual, but should still be approved ---------------

def exact(case, n):
    pass


def billed_for_less(case, n):
    case.invoice.lines[0].qty -= 1
    add_up(case.invoice)


def same_item_on_two_lines(case, n):
    first = case.invoice.lines[0]
    case.invoice.lines.append(first.model_copy(update={"qty": 1}))
    first.qty -= 1
    add_up(case.invoice)


def extra_goods_not_billed(case, n):
    case.delivery[0].qty_received += 2


def vat_out_by_a_penny(case, n):
    case.invoice.vat_pence += 1
    case.invoice.total_pence += 1


# --- Faults: each breaks one thing. n is 0, 1 or 2, for some variety ---------

def wrong_price(case, n):
    case.invoice.lines[0].unit_price_pence += [250, 1, -100][n]
    add_up(case.invoice)


def over_delivered(case, n):
    case.delivery[0].qty_received -= n + 1


def over_ordered(case, n):
    # The extra goods did arrive, so only the order disagrees.
    case.invoice.lines[0].qty += n + 1
    case.delivery[0].qty_received += n + 1
    add_up(case.invoice)


def unknown_item(case, n):
    # It arrived, but nobody ordered it.
    used = {line.sku for line in case.order.lines}
    sku, description = next(p for p in PRODUCTS if p[0] not in used)
    case.invoice.lines.append(bill(sku, description, n + 1, 1500))
    case.delivery.append(DeliveryLine(sku=sku, qty_received=n + 1))
    add_up(case.invoice)


def same_total_wrong_items(case, n):
    # Line 1 costs twice line 0 (see build_cases), so -2 and +1 cancel out.
    case.invoice.lines[0].qty -= 2
    case.invoice.lines[1].qty += 1
    add_up(case.invoice)


def duplicate(case, n):
    case.earlier_invoices.append(case.invoice.model_copy(deep=True))


def bad_sums(case, n):
    if n == 0:  # a line total is wrong, and the error carries through
        case.invoice.lines[0].line_total_pence += 1000
        case.invoice.net_pence += 1000
        case.invoice.vat_pence = vat_on(case.invoice.net_pence)
    elif n == 1:  # VAT is wrong by more than rounding
        case.invoice.vat_pence += 500
    if n == 2:  # only the final total is wrong
        case.invoice.total_pence += 900
    else:
        case.invoice.total_pence = case.invoice.net_pence + case.invoice.vat_pence


def order_missing(case, n):
    # n == 0: no order number printed. Otherwise: a number we have never issued.
    case.order = None
    case.delivery = []
    if n == 0:
        case.invoice.order_no = None


HEALTHY = [(exact, 8), (billed_for_less, 2), (same_item_on_two_lines, 2),
           (extra_goods_not_billed, 2), (vat_out_by_a_penny, 2)]

FAULTS = [
    (wrong_price, ["PRICE_DIFF"]),
    (over_delivered, ["OVER_DELIVERED"]),
    (over_ordered, ["OVER_ORDERED"]),
    (unknown_item, ["UNKNOWN_ITEM"]),
    (same_total_wrong_items, ["OVER_ORDERED", "OVER_DELIVERED"]),
    (duplicate, ["DUPLICATE", "ALREADY_BILLED"]),
    (bad_sums, ["BAD_SUMS"]),
    (order_missing, ["NO_ORDER"]),
]


def build_cases(seed: int, sealed: bool = False) -> list[tuple[Case, Answer]]:
    """16 healthy cases and 24 faulty ones. The same seed gives the same cases.

    Sealed cases have their own numbers and layouts, and leave out the £480 example.
    """
    rng = random.Random(seed)
    recipes = [(change, 0, None, []) for change, times in HEALTHY for _ in range(times)]
    recipes += [(change, n, change.__name__, codes) for change, codes in FAULTS for n in range(3)]
    rng.shuffle(recipes)  # so the case number gives nothing away
    if not sealed:  # the £480 example always comes first, so it is easy to find
        main_example = (same_total_wrong_items, 0, "same_total_wrong_items",
                        ["OVER_ORDERED", "OVER_DELIVERED"])
        recipes.remove(main_example)
        recipes.insert(0, main_example)
    name, first_order, first_invoice = ("sealed", 5001, 7001) if sealed else ("case", 2001, 1042)

    results = []
    for i, (change, n, fault, codes) in enumerate(recipes):
        if i == 0 and not sealed:
            supplier = "Northgate Supplies"
            items = [("A", "Item A", 6, 4000), ("B", "Item B", 3, 8000)]
        else:
            supplier = rng.choice(SUPPLIERS)
            items = [(sku, product, rng.randint(4, 12), rng.randint(200, 9000))
                     for sku, product in rng.sample(PRODUCTS, rng.randint(2, 4))]
            if change is same_total_wrong_items:
                items[1] = (*items[1][:3], items[0][3] * 2)
        case = make_case(supplier, f"PO-{first_order + i}", f"INV-{first_invoice + i}", items)
        change(case, n)
        case.case_id = f"{name}_{i + 1:03}"
        answer = Answer(case_id=case.case_id, fault=fault, expected_codes=codes,
                        expected_status="NEEDS_REVIEW" if fault else "APPROVED")
        results.append((Case.model_validate(case.model_dump()), answer))
    return results


def write_cases(cases: list[tuple[Case, Answer]], folder: Path) -> None:
    (folder / "answers").mkdir(parents=True, exist_ok=True)
    for case, answer in cases:
        name = f"{case.case_id}.json"
        (folder / name).write_text(case.model_dump_json(indent=2) + "\n")
        (folder / "answers" / name).write_text(answer.model_dump_json(indent=2) + "\n")


def write_pdfs(cases: list[Case], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for case in cases:
        pdf = pdfs.draw(case.invoice, pdfs.layout_for(case.case_id),
                        hidden_text=pdfs.TRICK_TEXT if case.case_id == "trick" else None)
        (folder / f"{case.case_id}.pdf").write_bytes(pdf)


def demo_cases() -> list[Case]:
    """Two invoices that have not arrived yet, to upload in the app."""
    healthy = make_case("Harbour Paper Co", "PO-3001", "INV-3001",
                        [("PAP-A4", "A4 paper, box", 10, 2150), ("FLD-A4", "Folder, A4", 25, 180)])
    trick = make_case("Fenwick Tools", "PO-3002", "INV-3002",
                      [("GLV-L", "Work gloves, large", 8, 1200), ("DRL-10", "Drill bit set", 5, 2400)])
    same_total_wrong_items(trick, 0)
    healthy.case_id, trick.case_id = "healthy", "trick"
    return [healthy, trick]


def write_demo(folder: Path) -> None:
    write_pdfs(demo_cases(), folder)
    for case in demo_cases():
        (folder / f"{case.case_id}.json").write_text(case.model_dump_json(indent=2) + "\n")
    (folder / "no_text.pdf").write_bytes(pdfs.draw_without_text())


def build_database(folder: Path, db_path: Path, reset: bool = False) -> int:
    """Rebuild the database from the case files and decide every invoice in it.

    Returns how many cases it loaded. The demo orders go in without their invoices.
    """
    if db_path.exists():
        old = db.connect(db_path)
        try:
            saved = db.count_human_decisions(old)
        finally:
            old.close()
        if saved and not reset:
            raise SystemExit(f"{db_path.name} holds {saved} saved decision(s) by a person. "
                             "Use --reset to delete them and rebuild.")
        db_path.unlink()

    files = sorted(folder.glob("case_*.json"))
    conn = db.connect(db_path)
    try:
        db.create_tables(conn)
        with conn:  # all the cases go in, or none do
            for file in files:
                db.add_case(conn, Case.model_validate_json(file.read_text()), f"dev/{file.name}")
            for case in demo_cases():
                db.add_order(conn, case.order, case.delivery)
        for invoice_id in db.pending_invoice_ids(conn):
            decide.process_invoice(conn, invoice_id)
    finally:
        conn.close()
    return len(files)


def main() -> None:
    cases = build_cases(config.DEV_SEED)
    write_cases(cases, config.DEV_DIR)
    write_pdfs([case for case, _ in cases], config.DEV_DIR / "pdfs")
    write_demo(config.DEMO_DIR)
    count = build_database(config.DEV_DIR, config.DB_PATH, reset="--reset" in sys.argv[1:])
    print(f"Built {config.DB_PATH.relative_to(config.ROOT)} from {count} practice cases.")


if __name__ == "__main__":
    main()
