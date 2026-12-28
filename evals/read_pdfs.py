"""Tests the AI reader on the practice PDFs. THIS SPENDS MONEY, after asking.

    python -m evals.read_pdfs small             5 PDFs: the trick, and one of each layout
    python -m evals.read_pdfs rest              the other 37
    python -m evals.read_pdfs small --report    show saved results, make no calls

Before every call it works out the most that call could cost, and stops if that
could take the run over the limit you agreed to. Saved readings are free.
These are practice results. Only the sealed test in Phase 4 is for publishing.
"""

import json
import sys
import time
from dataclasses import dataclass
from itertools import zip_longest

import config
from src import db, ingest, pdfs, reader
from src.models import Answer, Case, Reading, ReadingLine

RECORD = config.ROOT / "evals" / "practice_calls.json"  # time and cost of each paid call
SMALL = ["trick", "case_001", "case_002", "case_003", "case_004"]
# One of each healthy kind: exact, extra goods not billed, one item on two lines,
# billed for less than ordered, and VAT 1p out.
HEALTHY = ["case_008", "case_010", "case_017", "case_018", "case_022"]
DEMO_ANSWERS = {
    "healthy": Answer(case_id="healthy", fault=None, expected_status="APPROVED", expected_codes=[]),
    "trick": Answer(case_id="trick", fault="same_total_wrong_items", expected_status="NEEDS_REVIEW",
                    expected_codes=["OVER_ORDERED", "OVER_DELIVERED"]),
}


@dataclass
class Item:
    case: Case
    answer: Answer
    pdf: bytes
    text: str

    @property
    def name(self) -> str:
        return self.case.case_id

    @property
    def record_key(self) -> str:
        return reader.reading_path(self.pdf).stem  # changes with the PDF, prompt or model


def load(stage: str) -> list[Item]:
    rest = sorted({p.stem for p in config.DEV_DIR.glob("case_*.json")} - set(SMALL)) + ["healthy"]
    names = {"small": SMALL, "healthy": HEALTHY, "rest": rest}[stage]
    items = []
    for name in names:
        demo = name in DEMO_ANSWERS
        folder = config.DEMO_DIR if demo else config.DEV_DIR
        pdf = ((folder if demo else folder / "pdfs") / f"{name}.pdf").read_bytes()
        answer = DEMO_ANSWERS[name] if demo else Answer.model_validate_json(
            (folder / "answers" / f"{name}.json").read_text())
        items.append(Item(Case.model_validate_json((folder / f"{name}.json").read_text()),
                          answer, pdf, reader.extract_text(pdf)))
    return items


# --- Money --------------------------------------------------------------------

def cost(tokens_in: int, tokens_out: int) -> float:
    return (tokens_in * config.PRICE_IN + tokens_out * config.PRICE_OUT) / 1_000_000


def most_it_can_cost(item: Item) -> float:
    return cost(reader.most_tokens_in(item.text), config.MAX_OUTPUT_TOKENS)


def load_record() -> dict:
    return json.loads(RECORD.read_text()) if RECORD.exists() else {}


def run_calls(items: list[Item], limit: float) -> float:
    """Read each PDF once. Returns the most this run can have cost."""
    record, spent = load_record(), 0.0
    for item in items:
        worst = most_it_can_cost(item)
        if spent + worst > limit + 1e-9:
            print(f"Stopped before {item.name}: it could go over the ${limit:.2f} limit.")
            break
        usage, started, problem = [], time.perf_counter(), None
        try:
            # No automatic retries, because a retry could be billed as well.
            reader.save_reading(item.pdf, reader.claude_reader(item.text, max_retries=0, usage=usage))
        except reader.UnreadablePdf as error:
            problem = str(error)
        except reader.ReaderUnavailable as error:
            print(f"Stopped at {item.name}: {error}")
            return spent + worst  # it may or may not have been billed, so assume the most
        # If the reply was too broken to show its size, assume it cost the most.
        paid = cost(*usage[0]) if usage else worst
        spent += paid
        record[item.record_key] = {
            "case_id": item.name, "model": config.MODEL_NAME, "seconds": round(time.perf_counter() - started, 1),
            "tokens_in": usage[0][0] if usage else None, "tokens_out": usage[0][1] if usage else None,
            "dollars": round(paid, 5), "problem": problem}
        RECORD.write_text(json.dumps(record, indent=2) + "\n")  # saved each time, in case we stop
        print(f"{item.name}: {'could not be read' if problem else 'read'}, ${paid:.4f}")
    return spent


# --- Marking --------------------------------------------------------------------

def compare(expected: Reading, actual: Reading) -> tuple[int, list[str]]:
    """How many fields there are, and a note for each one not copied exactly."""
    pairs = [(name, value, getattr(actual, name)) for name, value in expected if name != "lines"]
    blank = ReadingLine(sku=None, description=None, qty=None, unit_price=None, line_total=None)
    for number, (want, got) in enumerate(zip_longest(expected.lines, actual.lines, fillvalue=blank), start=1):
        pairs += [(f"line {number} {name}", value, getattr(got, name)) for name, value in want]
    return len(pairs), [f"{name}: printed {want!r}, read {got!r}" for name, want, got in pairs if want != got]


def decide_case(item: Item, reading: Reading) -> tuple[str, list[str]]:
    """The tool's decision on this reading, with only this case's paperwork in the database."""
    conn = db.connect(":memory:")
    try:
        db.create_tables(conn)
        if item.case.order:
            db.add_order(conn, item.case.order, item.case.delivery)
        for earlier in item.case.earlier_invoices:
            db.add_invoice(conn, earlier, "earlier")
        invoice_id = ingest.decide_reading(conn, reading, item.text, item.name)
        return db.get_status(conn, invoice_id), db.get_issue_codes(conn, invoice_id)
    finally:
        conn.close()


def report(items: list[Item]) -> dict:
    record = load_record()
    counts = {"read": 0, "unreadable": 0, "fields": 0, "fields_right": 0, "decisions_right": 0,
              "false_approvals": 0}
    print()
    for item in items:
        call = record.get(item.record_key, {})
        reading = reader.saved_reading(item.pdf)
        if reading is None:
            if call.get("problem"):
                counts["unreadable"] += 1
                print(f"{item.name}: {call['problem']} It would go to a person.")
            else:
                print(f"{item.name}: Not measured yet")
            continue
        total, wrong = compare(pdfs.printed(item.case.invoice, pdfs.layout_for(item.name)), reading)
        status, codes = decide_case(item, reading)
        right = status == item.answer.expected_status and set(codes) == set(item.answer.expected_codes)
        counts["read"] += 1
        counts["fields"] += total
        counts["fields_right"] += total - len(wrong)
        counts["decisions_right"] += right
        counts["false_approvals"] += status == "APPROVED" and item.answer.expected_status != "APPROVED"
        print(f"{item.name}: {total - len(wrong)} of {total} fields, {status} {', '.join(codes)}"
              f"{'' if right else '  <-- WRONG DECISION'}")
        for note in wrong:
            print(f"    {note}")

    print(f"\nPractice PDFs only, {config.MODEL_NAME}")
    print(f"PDFs read:       {counts['read']} of {len(items)}")
    if counts["read"]:
        print(f"Fields right:    {counts['fields_right']} of {counts['fields']}")
        print(f"Decisions right: {counts['decisions_right']} of {counts['read']}")
        print(f"False approvals: {counts['false_approvals']}")
    calls = [record[i.record_key] for i in items if i.record_key in record]
    if calls:
        print(f"Per invoice:     ${sum(c['dollars'] for c in calls) / len(calls):.4f}, "
              f"{sum(c['seconds'] for c in calls) / len(calls):.1f} seconds")
    return counts


def main(args: list[str]) -> None:
    if not args or args[0] not in ("small", "rest") or args[1:] not in ([], ["--report"]):
        raise SystemExit(__doc__)
    items = load(args[0])
    if len(args) == 1:
        if args[0] == "rest" and any(reader.saved_reading(i.pdf) is None for i in load("small")):
            raise SystemExit("Run the small stage first, and check its results.")
        new = [item for item in items if reader.saved_reading(item.pdf) is None]
        if new:
            limit = sum(most_it_can_cost(item) for item in new)
            print(f"This will make {len(new)} paid calls to {config.MODEL_NAME}.")
            print(f"The most it can cost is ${limit:.2f}. It will probably cost much less.")
            if input("Type yes to go ahead: ").strip().lower() != "yes":
                raise SystemExit("Nothing was sent or spent.")
            print(f"This run cost at most ${run_calls(new, limit):.4f}.")
        else:
            print("Every PDF here has a saved reading, so nothing will be spent.")
    report(items)


if __name__ == "__main__":
    main(sys.argv[1:])
