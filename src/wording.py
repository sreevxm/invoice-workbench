"""Turns issue codes into plain sentences for the reviewer."""

from src.models import Issue

FIELD_NAMES = {
    "supplier": "supplier name", "invoice_no": "invoice number", "order_no": "order number",
    "net_pence": "total before VAT", "net": "total before VAT", "vat_pence": "VAT", "vat": "VAT",
    "total_pence": "final total", "total": "final total", "lines": "list of items",
    "sku": "product code", "description": "description", "qty": "quantity",
    "unit_price_pence": "unit price", "unit_price": "unit price",
    "line_total_pence": "line total", "line_total": "line total",
}


def pounds(pence: int | str | None) -> str:
    if pence is None:
        return "Not known"
    pence = int(pence)
    return f"£{pence // 100:,}.{pence % 100:02}"


def sentence(issue: Issue) -> str:
    item = f"Item {issue.sku}: " if issue.sku else ""
    expected, actual = issue.expected, issue.actual
    match issue.code:
        case "UNREADABLE" if expected == "pdf":
            return f"We could not read this invoice. {actual}"
        case "UNREADABLE":
            field = FIELD_NAMES.get(expected, expected)
            if actual is None:
                text = f"the {field} is missing or could not be understood."
            else:
                text = f"we read the {field} as “{actual}”, but that is not printed in the PDF."
        case "BAD_SUMS":
            text = f"the sums do not add up. We make it {pounds(expected)}, but the invoice says {pounds(actual)}."
        case "DUPLICATE":
            text = f"this supplier has already sent invoice {actual}."
        case "NO_ORDER":
            text = f"we have no order {actual}." if actual else "there is no order number on the invoice."
        case "WRONG_SUPPLIER":
            text = f"the invoice is from {actual}, but the order was placed with {expected}."
        case "ALREADY_BILLED":
            text = f"order {actual} has already been billed on another invoice."
        case "UNKNOWN_ITEM":
            text = "billed, but not on the order."
        case "PRICE_DIFF":
            text = f"billed at {pounds(actual)} each, but ordered at {pounds(expected)} each."
        case "OVER_ORDERED":
            text = f"billed for {actual}, but only {expected} were ordered."
        case "OVER_DELIVERED":
            text = f"billed for {actual}, but only {expected} were delivered."
        case _:
            text = f"one of our own checks stopped working ({expected}). Please check this invoice by hand."
    return item + (text if item else text[0].upper() + text[1:])


def explain(issues: list[Issue]) -> list[str]:
    """One sentence per problem. Our own failed checks go last.

    Over-ordered and over-delivered by the same amount become one sentence.
    """
    delivered = {(i.sku, i.expected) for i in issues if i.code == "OVER_DELIVERED"}
    merged = {(i.sku, i.expected) for i in issues if i.code == "OVER_ORDERED"} & delivered
    sentences = []
    for issue in sorted(issues, key=lambda i: i.code == "CHECK_FAILED"):
        if (issue.sku, issue.expected) in merged and issue.code == "OVER_DELIVERED":
            continue
        text = sentence(issue)
        if (issue.sku, issue.expected) in merged and issue.code == "OVER_ORDERED":
            text = text.replace("were ordered.", "were ordered and delivered.")
        sentences.append(text)
    return sentences
