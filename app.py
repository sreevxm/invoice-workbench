"""The review screen.

    .venv/bin/python -m streamlit run app.py

Everything that came from an invoice goes through escape() before it is put in
HTML, so an invoice cannot change this page.
"""

from collections import defaultdict
from contextlib import closing
from html import escape

import streamlit as st

import config
from src import db, decide, ingest, reader
from src.models import Issue, Paperwork
from src.wording import explain, pounds

def headline_amount(net: int | None, total: int | None) -> str:
    if net is not None:
        return f"{pounds(net)} + VAT"
    return f"{pounds(total)} total" if total is not None else "Amount not known"


def escape_label(invoice_no: str | None) -> str:
    """Button labels allow formatting, so keep only plain characters."""
    return "".join(c for c in invoice_no or "" if c.isalnum() or c in "-/ ")[:20] or "invoice"


def pair(label: str, value: str) -> str:
    return f'<div class="pair"><span>{label}</span><span>{value}</span></div>'


def barcode(number: str) -> str:
    """Decoration only: bars drawn from the number. It cannot be scanned."""
    bits = "".join(f"{ord(c) % 256:08b}" for c in (number or "none") * 12)[:112]
    bars = "".join(f'<b style="width:{1 + int(bits[i:i + 2], 2)}px;margin-right:{2 + int(bits[i + 2:i + 4], 2)}px"></b>'
                   for i in range(0, 112, 2) if i + 4 <= 112)
    return f'<div class="barcode" aria-hidden="true">{bars}</div>'


def papers_table(papers: Paperwork, issues: list[Issue]) -> str:
    """Invoice, order and delivery side by side, one row for each item."""
    # Which columns to box for each kind of problem.
    boxed = {"OVER_ORDERED": ("invoice", "order"), "OVER_DELIVERED": ("invoice", "delivery"),
             "PRICE_DIFF": ("invoice", "order"), "UNKNOWN_ITEM": ("invoice", "order"),
             "BAD_SUMS": ("invoice",), "UNREADABLE": ("invoice",)}
    problems = {(issue.sku, column) for issue in issues for column in boxed.get(issue.code, ())}

    cells, names = defaultdict(list), {}
    for line in papers.invoice.lines:
        names.setdefault(line.sku, line.description)
        qty = "?" if line.qty is None else line.qty
        cells[line.sku, "invoice"].append(
            f"{qty} × {pounds(line.unit_price_pence)} = {pounds(line.line_total_pence)}")
    for line in papers.order.lines if papers.order else []:
        names.setdefault(line.sku, line.description)
        cells[line.sku, "order"].append(f"{line.qty} × {pounds(line.unit_price_pence)}")
    for line in papers.delivery:
        cells[line.sku, "delivery"].append(f"{line.qty_received} received")

    empty = {"invoice": "Not billed", "order": "Not ordered", "delivery": "None received"}

    def flag(text: str) -> str:
        return f'<div class="problem"><strong>Check this</strong>{text}</div>'

    def cell(sku: str | None, column: str) -> str:
        text = "<br>".join(escape(x) for x in cells[sku, column]) or empty[column]
        return f'<td class="{column}">{flag(text) if (sku, column) in problems else text}</td>'

    rows = ""
    for i, (sku, name) in enumerate(names.items(), start=1):
        rows += (f'<tr{" class=last" if i == len(names) else ""}>'
                 f'<th scope="row" class="item">{escape(sku or "No product code")}<small>{escape(name or "")}</small></th>'
                 + "".join(cell(sku, column) for column in empty) + "</tr>")

    invoice, order = papers.invoice, papers.order
    billed = (pair("Before VAT", pounds(invoice.net_pence)) + pair("VAT", pounds(invoice.vat_pence))
              + pair("Total", pounds(invoice.total_pence)))
    if any(i.code == "BAD_SUMS" and i.sku is None for i in issues):
        billed = flag(billed)
    ordered = pair("Before VAT", pounds(sum(x.qty * x.unit_price_pence for x in order.lines))) if order else "No order found"
    received = pair("Items received", str(sum(x.qty_received for x in papers.delivery)))
    order_no = escape(invoice.order_no or "No order number")

    def stub(column: str, number: str, body: str, caption: str) -> str:
        return f'<td class="{column}">{body}{barcode(number)}<div class="caption">{caption}</div></td>'

    def title(column: str, name: str, number: str) -> str:
        return f'<th scope="col" class="{column} paper">{name}<small>{number}</small></th>'

    return ('<div class="panel"><table class="tickets"><thead><tr><th scope="col" class="item">Item</th>'
            + title("invoice", "Invoice", escape(invoice.invoice_no or "No invoice number"))
            + title("order", "Order", order_no) + title("delivery", "Delivery", f"For {order_no}")
            + f'</tr></thead><tbody>{rows}<tr class="stub"><th scope="row" class="item">Totals</th>'
            + stub("invoice", invoice.invoice_no or "", billed, "What they billed")
            + stub("order", invoice.order_no or "", ordered, "What we ordered")
            + stub("delivery", (invoice.order_no or "")[::-1], received, "What arrived")
            + "</tr></tbody></table></div>")


def pdf_path(source_file: str):
    if source_file.startswith("uploads/"):
        return config.DATA_DIR / source_file
    # Practice invoices arrived as JSON; this is the PDF made from the same data.
    return config.DEV_DIR / "pdfs" / source_file.replace("dev/", "").replace(".json", ".pdf")


def open_invoice(invoice_id: int | None) -> None:
    st.session_state.invoice_id = invoice_id


def upload_box(conn) -> None:
    with st.form("upload", clear_on_submit=True, border=False):
        file = st.file_uploader("Add an invoice (PDF)", type="pdf")
        sent = st.form_submit_button("Check invoice")
    if config.READER == "practice":
        st.caption("Practice reader: no AI is used. It only knows the PDFs in data/demo and data/dev/pdfs.")
    if not sent:
        return
    if file is None:
        st.info("Choose a PDF first.")
        return
    try:
        with st.spinner("Reading and checking the invoice…"):
            invoice_id = ingest.ingest_pdf(conn, file.getvalue())
    except reader.ReaderUnavailable as error:
        st.info(f"**The invoice was not checked, and nothing was saved.** {error} You can try again later.")
        return
    if db.get_status(conn, invoice_id) == "APPROVED":
        st.session_state.message = "Every check passed, so the invoice was approved."
        open_invoice(None)
    else:
        open_invoice(invoice_id)
    st.rerun()


def queue_page(conn) -> None:
    st.html('<div class="wordmark" aria-hidden="true"><span>WORKBENCH</span></div>'
            '<div class="bar"><span>Invoice checking</span><i>Invoice, order, delivery</i></div>')
    left, right = st.columns(2, gap="large", vertical_alignment="center")
    with left:
        upload_box(conn)
    right.html('<h1 class="headline">Every invoice checked against<br><i>what you ordered &amp; received</i></h1>')

    queue = db.get_review_queue(conn)
    st.html(f'<h2 class="section">Waiting <i>for you</i></h2><p class="label">{len(queue)} to review, highest value first</p>')
    if not queue:
        st.info("Nothing to review. New problems will appear here.")
        return
    for position, row in enumerate(queue, start=1):
        reasons = explain(db.get_issues(conn, row["id"]))
        more = f" (+{len(reasons) - 1} more)" if len(reasons) > 1 else ""
        with st.container(key=f"row-{row['id']}"):
            details, action = st.columns([5, 1.25], vertical_alignment="center")
            details.html(
                f'<div class="row"><span class="num">{position:02}.</span>'
                f'<span class="who">{escape(row["supplier"] or "Supplier not known")}'
                f'<small>{escape(row["invoice_no"] or "No invoice number")}</small></span>'
                f'<span class="amount">{headline_amount(row["net_pence"], row["total_pence"])}</span>'
                f'<span class="why">{escape(reasons[0] + more)}</span></div>')
            action.button(f"Review {escape_label(row['invoice_no'])}", key=f"open-{row['id']}",
                          on_click=open_invoice, args=(row["id"],), width="stretch")


def review_page(conn, invoice_id: int) -> None:
    st.button("← Back to the list", key="back", on_click=open_invoice, args=(None,))
    issues = db.get_issues(conn, invoice_id)
    reasons = "".join(f"<li>{escape(text)}</li>" for text in explain(issues))
    try:
        papers = db.get_paperwork(conn, invoice_id)
    except ValueError:  # stored values that our data shapes refuse
        papers = None

    if papers is None or not papers.invoice.lines:
        st.html('<h1 class="section">Invoice we <i>could not read</i></h1>')
        st.html(f'<ul class="reasons">{reasons}</ul>')
    else:
        invoice = papers.invoice
        st.html(f'<p class="label">Needs review / {escape(invoice.invoice_no or "No invoice number")} / '
                f'{escape(invoice.supplier or "Supplier not known")} / '
                f'{headline_amount(invoice.net_pence, invoice.total_pence)}</p>')
        st.html(f'<h1 class="headline">Why it <i>needs you</i></h1><ul class="reasons">{reasons}</ul>')
        st.html(papers_table(papers, issues))

    decision = st.container()
    with decision:
        st.html('<h2 class="section">Your <i>decision</i></h2>')
        with st.form("decision", border=False):
            note = st.text_area("Note (needed if you approve)", key=f"note-{invoice_id}")
            reject, approve = st.columns(2)
            rejected = reject.form_submit_button("Reject invoice", width="stretch")
            approved = approve.form_submit_button("Approve anyway", width="stretch")
    path = pdf_path(db.get_source_file(conn, invoice_id))
    if path.exists():
        pdf = path.read_bytes()
        st.html('<h2 class="section">Original <i>PDF</i></h2>')
        st.pdf(pdf, height=560, key=f"pdf-{invoice_id}", alt="The original invoice")
        st.download_button("Download the PDF", pdf, file_name=f"invoice-{invoice_id}.pdf", mime="application/pdf")
        with st.expander("Text found in the PDF"):
            try:
                st.text(reader.extract_text(pdf))
            except reader.UnreadablePdf as error:
                st.text(str(error))

    if rejected or approved:
        try:
            decide.record_review(conn, invoice_id, "APPROVED" if approved else "REJECTED", note)
        except ValueError as error:
            decision.info(str(error))
            return
        st.session_state.message = f"Saved. The invoice was {'approved' if approved else 'rejected'}."
        open_invoice(None)
        st.rerun()


def main() -> None:
    st.set_page_config(page_title="Invoice Workbench", layout="wide")
    st.html(config.ROOT / "app.css")
    if not config.DB_PATH.exists():
        st.title("Invoice Workbench")
        st.info("There is no database yet. Run this first, then reload the page:")
        st.code(".venv/bin/python -m src.generate", language="bash")
        return
    if message := st.session_state.pop("message", None):
        st.info(message)
        st.toast(message)  # also seen when the page is scrolled down
    with closing(db.connect(config.DB_PATH)) as conn:
        invoice_id = st.session_state.get("invoice_id")
        if invoice_id is None:
            queue_page(conn)
        else:
            review_page(conn, invoice_id)


main()
