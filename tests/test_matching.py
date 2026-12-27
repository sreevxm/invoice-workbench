"""One test (at least) per check in section 7 of the plan."""

import pytest

from src import matching, verify
from src.models import DeliveryLine, Invoice, InvoiceLine, Order, OrderLine, Paperwork


def bill(sku="A", qty=2, price=1000):
    return InvoiceLine(sku=sku, description="Thing", qty=qty, unit_price_pence=price,
                       line_total_pence=qty * price)


def paperwork(bills=None, **changes) -> Paperwork:
    """Healthy paperwork for 2 x A at £10.00, with any changes applied."""
    lines = [bill()] if bills is None else bills
    net = sum(x.line_total_pence for x in lines)
    papers = Paperwork(
        invoice=Invoice(supplier="Northgate Supplies", invoice_no="INV-1", order_no="PO-1",
                        lines=lines, net_pence=net, vat_pence=net // 5, total_pence=net + net // 5),
        order=Order(order_no="PO-1", supplier="Northgate Supplies",
                    lines=[OrderLine(sku="A", description="Thing", qty=2, unit_price_pence=1000)]),
        delivery=[DeliveryLine(sku="A", qty_received=2)],
        number_seen_before=False,
        order_billed_before=False,
    )
    for name, value in changes.items():
        target = papers if name in Paperwork.model_fields else papers.invoice
        setattr(target, name, value)
    return papers


def codes(issues):
    return [issue.code for issue in issues]


ALL_BUT_PRICE = [verify.check_readable, verify.check_sums, matching.check_history,
                 matching.check_order, matching.check_quantities]


def test_healthy_paperwork_raises_nothing():
    assert [i for check in ALL_BUT_PRICE for i in check(paperwork())] == []


@pytest.mark.parametrize("field", ["supplier", "invoice_no", "net_pence", "vat_pence", "total_pence"])
def test_unreadable_when_a_value_is_missing(field):
    assert codes(verify.check_readable(paperwork(**{field: None}))) == ["UNREADABLE"]


@pytest.mark.parametrize("field", ["sku", "qty", "unit_price_pence", "line_total_pence"])
def test_unreadable_when_a_line_value_is_missing(field):
    papers = paperwork()
    setattr(papers.invoice.lines[0], field, None)
    assert codes(verify.check_readable(papers)) == ["UNREADABLE"]


def test_unreadable_when_there_are_no_lines():
    # All the sums are zero, so nothing else would catch this.
    assert codes(verify.check_readable(paperwork(bills=[]))) == ["UNREADABLE"]


def test_bad_sums_line_total():
    papers = paperwork()
    papers.invoice.lines[0].line_total_pence = 2500
    assert "BAD_SUMS" in codes(verify.check_sums(papers))


@pytest.mark.parametrize("changes", [
    {"net_pence": 2001, "total_pence": 2401},
    {"vat_pence": 402, "total_pence": 2402},
    {"total_pence": 2401},  # a 1p difference is only allowed on VAT
])
def test_bad_sums(changes):
    assert codes(verify.check_sums(paperwork(**changes))) == ["BAD_SUMS"]


@pytest.mark.parametrize("vat", [399, 401])
def test_one_penny_of_vat_rounding_is_allowed(vat):
    assert verify.check_sums(paperwork(vat_pence=vat, total_pence=2000 + vat)) == []


@pytest.mark.parametrize("net, vat", [(48000, 9600), (2, 0), (3, 1), (7, 1), (8, 2)])
def test_vat_rounds_to_the_nearest_penny(net, vat):
    assert verify.vat_on(net) == vat


def test_duplicate():
    assert codes(matching.check_history(paperwork(number_seen_before=True))) == ["DUPLICATE"]


def test_already_billed():
    assert codes(matching.check_history(paperwork(order_billed_before=True))) == ["ALREADY_BILLED"]


def test_no_order():
    papers = paperwork(order=None, delivery=[])
    assert codes(matching.check_order(papers)) == ["NO_ORDER"]
    assert matching.check_quantities(papers) == []
    assert matching.check_prices(papers) == []


def test_wrong_supplier():
    assert codes(matching.check_order(paperwork(supplier="Fenwick Tools"))) == ["WRONG_SUPPLIER"]


def test_unknown_item():
    papers = paperwork(bills=[bill(), bill(sku="Z", qty=1)])
    papers.delivery.append(DeliveryLine(sku="Z", qty_received=1))
    assert codes(matching.check_order(papers)) == ["UNKNOWN_ITEM"]
    assert matching.check_quantities(papers) == []


def test_over_ordered():
    papers = paperwork(bills=[bill(qty=3)], delivery=[DeliveryLine(sku="A", qty_received=3)])
    issues = matching.check_quantities(papers)
    assert [(i.code, i.sku, i.expected, i.actual) for i in issues] == [("OVER_ORDERED", "A", "2", "3")]


def test_over_delivered():
    papers = paperwork(delivery=[DeliveryLine(sku="A", qty_received=1)])
    issues = matching.check_quantities(papers)
    assert [(i.code, i.sku, i.expected, i.actual) for i in issues] == [("OVER_DELIVERED", "A", "1", "2")]


def test_over_delivered_when_nothing_arrived():
    assert codes(matching.check_quantities(paperwork(delivery=[]))) == ["OVER_DELIVERED"]


def test_repeated_lines_are_added_up():
    # Each line alone looks fine. Together they bill for 4, and only 2 were ordered.
    papers = paperwork(bills=[bill(qty=2), bill(qty=2)])
    assert codes(matching.check_quantities(papers)) == ["OVER_ORDERED", "OVER_DELIVERED"]


def test_billing_for_less_is_fine():
    assert matching.check_quantities(paperwork(bills=[bill(qty=1)])) == []


# --- check_price: Sree writes ------------------------------------------------

ORDERED = OrderLine(sku="A", description="Thing", qty=2, unit_price_pence=1000)


@pytest.mark.sree
def test_check_price_same_price():
    assert matching.check_price(bill(price=1000), ORDERED) is None


@pytest.mark.sree
@pytest.mark.parametrize("price", [1001, 999, 5000])
def test_check_price_any_difference(price):
    issue = matching.check_price(bill(price=price), ORDERED)
    assert (issue.sku, issue.code, issue.expected, issue.actual) == ("A", "PRICE_DIFF", "1000", str(price))


@pytest.mark.sree
def test_check_price_ignores_quantity():
    assert matching.check_price(bill(qty=1, price=1000), ORDERED) is None
