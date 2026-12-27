"""Checks the invoice on its own: is everything there, and do the sums add up?

Phase 3 adds a check that every value really appears in the PDF.
"""

import config
from src.models import Issue, Paperwork


def line_total(qty: int, unit_price_pence: int) -> int:
    """What one invoice line should cost, in whole pence. 4 at £40.00 is 16000."""
    # type() rather than isinstance(), because Python counts True as an int.
    if type(qty) is not int or type(unit_price_pence) is not int:
        raise ValueError("qty and unit_price_pence must be whole numbers")
    return qty * unit_price_pence


def vat_on(net_pence: int) -> int:
    """VAT in whole pence, with half a penny rounded up. Uses no decimals."""
    return (net_pence * config.VAT_PERCENT + 50) // 100


def check_readable(papers: Paperwork) -> list[Issue]:
    """UNREADABLE: a required value is missing. A missing order number is NO_ORDER instead."""
    invoice = papers.invoice
    issues = [Issue(code="UNREADABLE", expected=field)
              for field in ("supplier", "invoice_no", "net_pence", "vat_pence", "total_pence")
              if getattr(invoice, field) is None]
    if not invoice.lines:
        issues.append(Issue(code="UNREADABLE", expected="lines"))
    for line in invoice.lines:
        issues += [Issue(code="UNREADABLE", sku=line.sku, expected=field)
                   for field in ("sku", "qty", "unit_price_pence", "line_total_pence")
                   if getattr(line, field) is None]
    return issues


def check_sums(papers: Paperwork) -> list[Issue]:
    """BAD_SUMS: lines, net, VAT or total do not add up. Sums with a missing value are skipped."""
    invoice = papers.invoice
    issues = []

    def compare(expected: int, actual: int, allowed: int = 0, sku: str | None = None) -> None:
        if abs(expected - actual) > allowed:
            issues.append(Issue(code="BAD_SUMS", sku=sku, expected=str(expected), actual=str(actual)))

    for line in invoice.lines:
        if None not in (line.qty, line.unit_price_pence, line.line_total_pence):
            compare(line_total(line.qty, line.unit_price_pence), line.line_total_pence, sku=line.sku)

    line_totals = [line.line_total_pence for line in invoice.lines]
    net, vat, total = invoice.net_pence, invoice.vat_pence, invoice.total_pence
    if net is not None and None not in line_totals:
        compare(sum(line_totals), net)
    if None not in (net, vat):
        compare(vat_on(net), vat, allowed=1)  # suppliers round VAT in different ways
    if None not in (net, vat, total):
        compare(net + vat, total)
    return issues
