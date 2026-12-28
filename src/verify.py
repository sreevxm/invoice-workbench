"""Checks the invoice on its own: did we read it correctly, and do the sums add up?"""

import re

import config
from src.models import Issue, Paperwork, Reading


def value_in_text(value: str, pdf_text: str) -> bool:
    """Is this whole value printed in the PDF? "4" is not found in "14", "4.50" or "X-4"."""
    value = " ".join(value.split())
    pdf_text = " ".join(pdf_text.split())
    if not value:
        return False
    before = r"(?<![\w-])(?<!\d[.,])"  # not straight after a letter, digit, hyphen, or "1,"
    after = r"(?![\w-])(?![.,]\d)"     # not straight before a letter, digit, hyphen, or ".5"
    return re.search(before + re.escape(value) + after, pdf_text) is not None


def check_against_text(reading: Reading, pdf_text: str) -> list[Issue]:
    """UNREADABLE: the AI returned a value that is not printed in the PDF.

    This shows the value is somewhere on the page, not that it is in the right
    place. If the AI swaps two quantities, the sums check has to catch it.
    """
    values = [(None, name, value) for name, value in reading if name != "lines"]
    values += [(line.sku, name, value) for line in reading.lines for name, value in line]
    return [Issue(code="UNREADABLE", sku=sku, expected=name, actual=value)
            for sku, name, value in values
            if value is not None and not value_in_text(value, pdf_text)]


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
