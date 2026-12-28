"""Checks the friend's folder and copies it into data/friend, ready for the test.

    python -m evals.import_friend path/to/their/folder

It never prints an answer, so the person running the tool cannot see them early.
Problems are listed in plain words, to send back to the friend.
"""

import csv
import io
import shutil
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

import config
from src.ingest import NOTHING_READ
from src.models import Answer, Case, DeliveryLine, Order, OrderLine

REASONS = {"wrong price": "PRICE_DIFF", "more than ordered": "OVER_ORDERED",
           "more than delivered": "OVER_DELIVERED", "not on the order": "UNKNOWN_ITEM",
           "sums are wrong": "BAD_SUMS", "already billed": "ALREADY_BILLED",
           "no such order": "NO_ORDER", "wrong supplier": "WRONG_SUPPLIER",
           "something else": "OTHER"}  # OTHER never matches, so it cannot earn a "right reason"
COLUMNS = {
    "paperwork.csv": ["invoice_file", "order_no", "supplier", "item_code", "item_name",
                      "ordered_qty", "price_each", "received_qty"],
    "answers.csv": ["invoice_file", "right_answer", "whats_wrong", "earlier_invoice_no", "notes"],
}


class Problem(Exception):
    """Something the friend needs to fix."""


def read_rows(path: Path) -> list[dict]:
    """Rows as plain text, without the example or empty rows."""
    if not path.exists():
        raise Problem(f"{path.name} is missing.")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:  # how Excel on Windows may save it
        text = data.decode("cp1252", errors="replace")
    rows = list(csv.DictReader(io.StringIO(text, newline="")))
    if not rows or any(name not in rows[0] for name in COLUMNS[path.name]):
        raise Problem(f"{path.name}: the top row has changed, or the file is not saved as CSV.")
    rows = [{name: (row[name] or "").strip() for name in COLUMNS[path.name]} for row in rows]
    return [row for row in rows if any(row.values()) and row["invoice_file"] != "example.pdf"]


def whole(text: str, column: str) -> int:
    if not (text.isascii() and text.isdigit()):
        raise Problem(f"{column} should be a whole number, not {text!r}.")
    return int(text)


def pence(text: str) -> int:
    try:
        amount = Decimal(text.replace("£", "").replace(",", "")) * 100
        if amount >= 0 and amount == int(amount):
            return int(amount)
    except (InvalidOperation, ValueError, OverflowError):
        pass
    raise Problem(f"price_each should look like 40.00, not {text!r}.")


def make_order(rows: list[dict]) -> tuple[Order | None, list[DeliveryLine]]:
    if not rows:
        return None, []
    if len({(row["order_no"], row["supplier"]) for row in rows}) != 1:
        raise Problem("order_no and supplier should be the same on all of its rows in paperwork.csv.")
    if not all(row["order_no"] and row["supplier"] and row["item_code"] for row in rows):
        raise Problem("order_no, supplier and item_code cannot be empty in paperwork.csv.")
    if len({row["item_code"] for row in rows}) != len(rows):
        raise Problem("the same item_code is on two rows in paperwork.csv. Put them on one row.")
    lines, delivery = [], []
    for row in rows:
        delivery.append(DeliveryLine(sku=row["item_code"], qty_received=whole(row["received_qty"], "received_qty")))
        if row["ordered_qty"] or row["price_each"]:
            qty = whole(row["ordered_qty"], "ordered_qty")
            if qty == 0:
                raise Problem("ordered_qty cannot be 0. Leave it and price_each empty if nobody ordered the item.")
            lines.append(OrderLine(sku=row["item_code"], description=row["item_name"], qty=qty,
                                   unit_price_pence=pence(row["price_each"])))
    if not lines:
        raise Problem("its order in paperwork.csv has no ordered items.")
    return Order(order_no=rows[0]["order_no"], supplier=rows[0]["supplier"], lines=lines), delivery


def make_case(name: str, row: dict, paperwork: list[dict]) -> tuple[Case, Answer]:
    order, delivery = make_order(paperwork)
    earlier = []
    if row["earlier_invoice_no"]:
        if order is None:
            raise Problem("it has an earlier_invoice_no, but no order in paperwork.csv.")
        earlier = [NOTHING_READ.model_copy(update={
            "supplier": order.supplier, "invoice_no": row["earlier_invoice_no"], "order_no": order.order_no})]

    decision = row["right_answer"].upper()
    reasons = [reason.strip().lower() for reason in row["whats_wrong"].split(";") if reason.strip()]
    if decision not in ("APPROVE", "REVIEW"):
        raise Problem("right_answer should be APPROVE or REVIEW.")
    if unknown := [reason for reason in reasons if reason not in REASONS]:
        raise Problem(f"whats_wrong has a reason that is not on the list: {', '.join(unknown)}.")
    if (decision == "REVIEW") != bool(reasons):
        raise Problem("whats_wrong should be filled in for REVIEW, and empty for APPROVE.")
    if "already billed" in reasons and not earlier:
        raise Problem("it says already billed, so it needs an earlier_invoice_no.")

    # The invoice itself is only in the PDF. Reading it is the tool's job.
    case = Case(case_id=name, order=order, delivery=delivery, earlier_invoices=earlier, invoice=NOTHING_READ)
    return case, Answer(case_id=name, fault="; ".join(reasons) or None,
                        expected_status="NEEDS_REVIEW" if reasons else "APPROVED",
                        expected_codes=[REASONS[reason] for reason in reasons])


def check(folder: Path) -> list[tuple[Path, Case, Answer]]:
    """Read the whole folder. Raises Problem listing everything to fix."""
    answers, paperwork = read_rows(folder / "answers.csv"), read_rows(folder / "paperwork.csv")
    files = [row["invoice_file"] for row in answers]
    problems, results = [], []
    if not answers:
        problems.append("answers.csv has no invoices in it.")
    problems += [f"{name}: listed twice in answers.csv." for name in sorted({f for f in files if files.count(f) > 1})]
    problems += [f"{name or 'A row with no invoice_file'}: in paperwork.csv, but not in answers.csv."
                 for name in sorted({row["invoice_file"] for row in paperwork} - set(files))]
    order_files = {}
    for row in paperwork:
        order_files.setdefault(row["order_no"], set()).add(row["invoice_file"])
    problems += [f"Order {number} is used for more than one invoice. Give each invoice its own order."
                 for number, used in order_files.items() if len(used) > 1]
    for number, row in enumerate(answers, start=1):
        name = row["invoice_file"]
        try:
            if Path(name).name != name or not name.lower().endswith(".pdf"):
                raise Problem("invoice_file should be a PDF file name, such as invoice_01.pdf.")
            if not (folder / name).is_file():
                raise Problem("the PDF is not in the folder.")
            if not (folder / name).read_bytes()[:1024].count(b"%PDF-"):
                raise Problem("this is not a real PDF.")
            case, answer = make_case(f"friend_{number:02}", row,
                                     [p for p in paperwork if p["invoice_file"] == name])
            results.append((folder / name, case, answer))
        except Problem as error:
            problems.append(f"{name or f'Row {number}'}: {error}")
    if problems:
        raise Problem("\n".join(f"- {problem}" for problem in problems))
    return results


def import_folder(folder: Path) -> int:
    if config.FRIEND_DIR.exists():
        raise SystemExit("data/friend already exists. It is never replaced, so results cannot be mixed up.")
    try:
        results = check(folder)
    except Problem as error:
        raise SystemExit(f"Nothing was copied. Please ask your friend to fix:\n{error}") from error
    for name in ("pdfs", "answers", "original"):
        (config.FRIEND_DIR / name).mkdir(parents=True)
    for pdf, case, answer in results:
        shutil.copyfile(pdf, config.FRIEND_DIR / "pdfs" / f"{case.case_id}.pdf")
        (config.FRIEND_DIR / f"{case.case_id}.json").write_text(case.model_dump_json(indent=2) + "\n")
        (config.FRIEND_DIR / "answers" / f"{case.case_id}.json").write_text(answer.model_dump_json(indent=2) + "\n")
    for name in COLUMNS:  # keep what the friend wrote, including the notes
        shutil.copyfile(folder / name, config.FRIEND_DIR / "original" / name)
    return len(results)


def main(args: list[str]) -> None:
    if len(args) != 1 or not Path(args[0]).is_dir():
        raise SystemExit(__doc__)
    count = import_folder(Path(args[0]))
    print(f"Copied {count} invoices into data/friend. The answers were checked, but are not shown.")
    if count != 10:
        print("The plan was 10 invoices, so the results must say how many there really were.")


if __name__ == "__main__":
    main(sys.argv[1:])
