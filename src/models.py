"""Data shapes. Pydantic rejects badly shaped data before it reaches the database."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# strict=True means 40.0 or "40" is refused, not quietly converted.
Pence = Annotated[int, Field(strict=True, ge=0)]
Quantity = Annotated[int, Field(strict=True, gt=0)]


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrderLine(Shape):
    sku: str
    description: str
    qty: Quantity
    unit_price_pence: Pence


class Order(Shape):
    order_no: str
    supplier: str
    lines: list[OrderLine]


class DeliveryLine(Shape):
    sku: str
    qty_received: Annotated[int, Field(strict=True, ge=0)]


# On invoices, None means "this value was missing". The key must still be there.
class InvoiceLine(Shape):
    sku: str | None
    description: str | None
    qty: Quantity | None
    unit_price_pence: Pence | None
    line_total_pence: Pence | None


class Invoice(Shape):
    supplier: str | None
    invoice_no: str | None
    order_no: str | None
    lines: list[InvoiceLine]
    net_pence: Pence | None
    vat_pence: Pence | None
    total_pence: Pence | None


class ReadingLine(Shape):
    sku: str | None
    description: str | None
    qty: str | None
    unit_price: str | None
    line_total: str | None


class Reading(Shape):
    """What the AI may return: values copied exactly as printed, and nothing else.

    There is no approval field, and extra fields are refused.
    """

    supplier: str | None
    invoice_no: str | None
    order_no: str | None
    lines: list[ReadingLine]
    net: str | None
    vat: str | None
    total: str | None


class Paperwork(Shape):
    """Everything the checks need to know about one invoice."""

    invoice: Invoice
    order: Order | None
    delivery: list[DeliveryLine]
    number_seen_before: bool   # this supplier already sent this invoice number
    order_billed_before: bool  # an earlier invoice already uses this order


class Issue(Shape):
    """One problem found. Money in expected and actual is in pence."""

    code: Literal["UNREADABLE", "BAD_SUMS", "DUPLICATE", "NO_ORDER", "WRONG_SUPPLIER",
                  "ALREADY_BILLED", "UNKNOWN_ITEM", "PRICE_DIFF", "OVER_ORDERED",
                  "OVER_DELIVERED",
                  "CHECK_FAILED"]  # our own code crashed, so a person must look
    sku: str | None = None  # None means the problem is with the whole invoice
    expected: str | None = None
    actual: str | None = None


class Case(Shape):
    """One test case: the paperwork only, never the right answer."""

    case_id: str
    order: Order | None
    delivery: list[DeliveryLine]
    earlier_invoices: list[Invoice]  # already received before the one being tested
    invoice: Invoice


class Answer(Shape):
    """The right answer for one case, kept in a separate file."""

    case_id: str
    fault: str | None  # None means healthy
    expected_status: str
    expected_codes: list[str]
