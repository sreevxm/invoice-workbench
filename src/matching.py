"""Compares the invoice with the order, the delivery and earlier invoices.

Items are matched by SKU only, never by name. Lines with a missing value are
skipped here because verify.check_readable already sends them to review.
"""

from collections import Counter

from src.models import InvoiceLine, Issue, OrderLine, Paperwork


def check_price(invoice_line: InvoiceLine, order_line: OrderLine) -> Issue | None:
    """PRICE_DIFF for one pair of lines: any difference counts, higher or lower, even 1p."""
    if invoice_line.unit_price_pence == order_line.unit_price_pence:
        return None
    return Issue(code="PRICE_DIFF", sku=order_line.sku,
                 expected=str(order_line.unit_price_pence),
                 actual=str(invoice_line.unit_price_pence))


def check_history(papers: Paperwork) -> list[Issue]:
    """DUPLICATE and ALREADY_BILLED."""
    issues = []
    if papers.number_seen_before:
        issues.append(Issue(code="DUPLICATE", actual=papers.invoice.invoice_no))
    if papers.order_billed_before:
        issues.append(Issue(code="ALREADY_BILLED", actual=papers.invoice.order_no))
    return issues


def check_order(papers: Paperwork) -> list[Issue]:
    """NO_ORDER, WRONG_SUPPLIER and UNKNOWN_ITEM."""
    invoice, order = papers.invoice, papers.order
    if order is None:
        return [Issue(code="NO_ORDER", actual=invoice.order_no)]
    issues = []
    if invoice.supplier is not None and invoice.supplier != order.supplier:
        issues.append(Issue(code="WRONG_SUPPLIER", expected=order.supplier, actual=invoice.supplier))
    on_order = {line.sku for line in order.lines}
    billed = dict.fromkeys(line.sku for line in invoice.lines if line.sku is not None)
    issues += [Issue(code="UNKNOWN_ITEM", sku=sku) for sku in billed if sku not in on_order]
    return issues


def check_prices(papers: Paperwork) -> list[Issue]:
    """PRICE_DIFF, using check_price on every pair of lines for the same item."""
    if papers.order is None:
        return []
    results = [check_price(billed, ordered)
               for billed in papers.invoice.lines if billed.unit_price_pence is not None
               for ordered in papers.order.lines if ordered.sku == billed.sku]
    return [issue for issue in results if issue is not None]


def check_quantities(papers: Paperwork) -> list[Issue]:
    """OVER_ORDERED and OVER_DELIVERED. Repeated lines for one item are added up first."""
    if papers.order is None:
        return []
    billed, ordered, delivered = Counter(), Counter(), Counter()
    for line in papers.invoice.lines:
        if line.sku is not None and line.qty is not None:
            billed[line.sku] += line.qty
    for line in papers.order.lines:
        ordered[line.sku] += line.qty
    for line in papers.delivery:
        delivered[line.sku] += line.qty_received

    issues = []
    for sku, qty in billed.items():
        # An item missing from the order is UNKNOWN_ITEM, not OVER_ORDERED.
        if sku in ordered and qty > ordered[sku]:
            issues.append(Issue(code="OVER_ORDERED", sku=sku, expected=str(ordered[sku]), actual=str(qty)))
        if qty > delivered[sku]:  # a Counter gives 0 for an item that never arrived
            issues.append(Issue(code="OVER_DELIVERED", sku=sku, expected=str(delivered[sku]), actual=str(qty)))
    return issues
