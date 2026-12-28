"""Drives the real review screen without a browser."""

import re

import pytest
from streamlit.testing.v1 import AppTest

import config
from src import db, generate, ingest


@pytest.fixture
def path(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "READER", "practice")
    return path


@pytest.fixture
def built(path):
    generate.build_database(config.DEV_DIR, path)
    return path


def run():
    app = AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=20).run()
    assert not app.exception
    return app


def click(app, label):
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception
    return app


def shown(app):
    """All the text on the page, without its HTML tags."""
    values = [x.value for kind in (app.title, app.info, app.text) for x in kind]
    return " ".join(re.sub(r"<[^>]+>", "", x) for x in values + [h.proto.body for h in app.get("html")])


def test_no_database_yet(path):
    assert "There is no database yet" in shown(run())


def test_empty_queue(path):
    conn = db.connect(path)
    db.create_tables(conn)
    conn.close()
    assert "Nothing to review" in shown(run())


def test_queue_is_highest_value_first(built):
    conn = db.connect(built)
    totals = [row["total_pence"] for row in db.get_review_queue(conn)]
    conn.close()
    assert totals == sorted(totals, reverse=True)
    assert "24 to review" in shown(run())


def test_approving_needs_a_note_then_saves(built):
    app = click(run(), "Review INV-1042")
    assert "£480.00 + VAT" in shown(app)
    click(app, "Approve anyway")
    assert "Add a note" in shown(app)
    app.text_area[0].input("Agreed with supplier")
    click(app, "Approve anyway")
    assert "The invoice was approved" in shown(app) and "23 to review" in shown(app)
    conn = db.connect(built)
    last = conn.execute("SELECT outcome, note FROM decisions ORDER BY id DESC").fetchone()
    conn.close()
    assert tuple(last) == ("APPROVED", "Agreed with supplier")


def test_every_invoice_in_the_queue_opens(built):
    app = run()
    for label in [b.label for b in app.button if b.label.startswith("Review ")]:
        click(app, label)
        assert "Note (needed" in " ".join(t.label for t in app.text_area) and "Your decision" in shown(app)
        click(app, "← Back to the list")


def test_unreadable_invoice_opens(built):
    conn = db.connect(built)
    ingest.ingest_pdf(conn, (config.DEMO_DIR / "no_text.pdf").read_bytes())
    conn.close()
    app = click(run(), "Review invoice")
    assert "Invoice we could not read" in shown(app)


def test_html_from_an_invoice_is_not_run(built):
    conn = db.connect(built)
    with conn:
        conn.execute("UPDATE invoice_lines SET description = '<script>bad()</script>'")
        conn.execute("UPDATE invoice_lines SET sku = '<img src=x>'")
    conn.close()
    app = click(run(), "Review INV-1042")
    page = " ".join(h.proto.body for h in app.get("html"))
    assert "&lt;img src=x&gt;" in page and "<img" not in page and "<script" not in page


def test_the_original_pdf_is_shown(built):
    app = click(run(), "Review INV-1042")
    assert len(app.get("bidi_component") + app.get("component_instance")) == 1
