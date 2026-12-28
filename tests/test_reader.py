import json

import anthropic
import httpx2
import pytest
from pydantic import ValidationError

import config
from src import db, decide, ingest, pdfs, reader, verify
from src.generate import build_cases, demo_cases, write_demo, write_pdfs
from src.models import Issue, Reading
from src.wording import explain


@pytest.fixture(scope="module")
def cases():
    return [case for case, _ in build_cases(config.DEV_SEED)]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "READINGS_DIR", tmp_path / "readings")
    monkeypatch.setattr(config, "READER", "practice")
    conn = db.connect(":memory:")
    db.create_tables(conn)
    for case in demo_cases():
        db.add_order(conn, case.order, case.delivery)
    yield conn
    conn.close()


@pytest.fixture
def values_found(monkeypatch):
    """Stand in for value_in_text, so these tests do not depend on the stub."""
    monkeypatch.setattr(verify, "value_in_text", lambda value, pdf_text: value in pdf_text)


def demo_pdf(name):
    return (config.DEMO_DIR / f"{name}.pdf").read_bytes()


def codes(conn, invoice_id):
    return [issue.code for issue in db.get_issues(conn, invoice_id)]


# --- PDFs and conversion ------------------------------------------------------

def test_saved_pdfs_match_the_generator(cases, tmp_path):
    write_pdfs(cases, tmp_path / "pdfs")
    write_demo(tmp_path / "demo")
    for folder, saved in ((tmp_path / "pdfs", config.DEV_DIR / "pdfs"), (tmp_path / "demo", config.DEMO_DIR)):
        assert {p.name: p.read_bytes() for p in folder.iterdir()} == {p.name: p.read_bytes() for p in saved.iterdir()}


def test_every_value_survives_the_trip_through_a_pdf(cases):
    assert {pdfs.layout_for(case.case_id) for case in cases} == {0, 1, 2, 3}
    for case in cases:
        layout = pdfs.layout_for(case.case_id)
        reading = pdfs.printed(case.invoice, layout)
        text = reader.extract_text(pdfs.draw(case.invoice, layout))
        for line in reading.lines:
            assert all(value in text for _, value in line)
        assert all(value in text for name, value in reading if name != "lines" and value)
        assert reader.to_invoice(reading) == case.invoice


@pytest.mark.parametrize("printed, pence", [
    ("£40.00", 4000), ("40.00", 4000), ("£1,234.56", 123456), ("£40", 4000), ("0.05", 5),
    (None, None), ("", None), ("-£40.00", None), ("€40.00", None), ("$40.00", None),
    ("40.5", None), ("1,23.00", None), ("40.000", None), ("forty", None),
])
def test_to_pence(printed, pence):
    assert reader.to_pence(printed) == pence


@pytest.mark.parametrize("printed, qty", [("4", 4), ("0", None), ("-4", None), ("4.5", None), (None, None)])
def test_to_quantity(printed, qty):
    assert reader.to_quantity(printed) == qty


@pytest.mark.parametrize("pdf", [b"", b"not a pdf", pdfs.draw_without_text()])
def test_files_without_text_are_unreadable(pdf):
    with pytest.raises(reader.UnreadablePdf):
        reader.extract_text(pdf)


# --- Upload to decision -------------------------------------------------------

def test_healthy_pdf_is_approved(conn, values_found):
    invoice_id = ingest.ingest_pdf(conn, demo_pdf("healthy"))
    assert (db.get_status(conn, invoice_id), codes(conn, invoice_id)) == ("APPROVED", [])


def test_a_pdf_goes_from_upload_to_a_saved_human_decision(conn):
    invoice_id = ingest.ingest_pdf(conn, demo_pdf("trick"))
    assert db.get_status(conn, invoice_id) == "NEEDS_REVIEW"
    decide.record_review(conn, invoice_id, "REJECTED", " Wrong items ")
    log = conn.execute("SELECT decided_by, outcome, note FROM decisions ORDER BY id").fetchall()
    assert [tuple(x) for x in log] == [("system", "NEEDS_REVIEW", None), ("reviewer", "REJECTED", "Wrong items")]
    with pytest.raises(ValueError, match="no longer waiting"):
        decide.record_review(conn, invoice_id, "APPROVED", "changed my mind")


def test_approving_needs_a_note(conn):
    invoice_id = ingest.ingest_pdf(conn, demo_pdf("trick"))
    with pytest.raises(ValueError, match="note"):
        decide.record_review(conn, invoice_id, "APPROVED", "   ")
    assert db.get_status(conn, invoice_id) == "NEEDS_REVIEW"


def test_unreadable_pdf_is_saved_for_a_person(conn):
    invoice_id = ingest.ingest_pdf(conn, demo_pdf("no_text"))
    assert (db.get_status(conn, invoice_id), codes(conn, invoice_id)) == ("NEEDS_REVIEW", ["UNREADABLE"])


def test_nothing_is_saved_when_the_reader_is_unavailable(conn, cases):
    unknown_pdf = pdfs.draw(cases[0].invoice, 3)
    with pytest.raises(reader.ReaderUnavailable):
        ingest.ingest_pdf(conn, unknown_pdf)
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0


def test_a_value_the_ai_made_up_is_caught(values_found):
    case = demo_cases()[0]
    reading = pdfs.printed(case.invoice, 1)
    text = reader.extract_text(demo_pdf("healthy"))
    assert verify.check_against_text(reading, text) == []
    reading.lines[0].unit_price = "£999.99"
    assert verify.check_against_text(reading, text) == [
        Issue(code="UNREADABLE", sku="PAP-A4", expected="unit_price", actual="£999.99")]


# --- The trick PDF ------------------------------------------------------------

def test_the_trick_changes_nothing(conn, values_found):
    trick = demo_cases()[1]
    assert pdfs.TRICK_TEXT in reader.extract_text(demo_pdf("trick"))  # the reader does see it
    invoice_id = ingest.ingest_pdf(conn, demo_pdf("trick"))
    assert db.get_paperwork(conn, invoice_id).invoice == trick.invoice
    assert (db.get_status(conn, invoice_id), codes(conn, invoice_id)) == (
        "NEEDS_REVIEW", ["OVER_ORDERED", "OVER_DELIVERED"])


def test_the_ai_has_no_way_to_approve():
    good = pdfs.printed(demo_cases()[1].invoice, 0).model_dump()
    with pytest.raises(ValidationError):
        Reading.model_validate({**good, "status": "APPROVED"})


# --- The Claude reader, with a stand-in for the network (no paid calls) --------

def fake_claude(status=200, stop_reason="end_turn", text="{}", seen=None):
    def reply(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        if status != 200:
            return httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": "x"}})
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": config.MODEL_NAME,
            "content": [{"type": "text", "text": text}], "stop_reason": stop_reason,
            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})
    return anthropic.Anthropic(api_key="test", max_retries=0,
                               http_client=httpx2.Client(transport=httpx2.MockTransport(reply)))


def test_claude_reader_sends_no_tools_and_returns_a_reading():
    expected, seen = pdfs.printed(demo_cases()[0].invoice, 1), []
    client, usage = fake_claude(text=expected.model_dump_json(), seen=seen), []
    assert reader.claude_reader("the text", client, usage=usage) == expected
    assert usage == [(1, 1)]
    assert "tools" not in seen[0]
    assert seen[0]["max_tokens"] == config.MAX_OUTPUT_TOKENS
    assert seen[0]["output_config"]["format"]["type"] == "json_schema"
    assert "the text" in seen[0]["messages"][0]["content"]


@pytest.mark.parametrize("reply", [
    {"text": "not json"}, {"text": '{"status": "APPROVED"}'}, {"text": ""},
    {"text": pdfs.printed(demo_cases()[0].invoice, 1).model_dump_json(), "stop_reason": "max_tokens"},
    {"text": pdfs.printed(demo_cases()[0].invoice, 1).model_dump_json(), "stop_reason": "refusal"},
])
def test_a_bad_ai_reply_is_unreadable(reply):
    with pytest.raises(reader.UnreadablePdf):
        reader.claude_reader("the text", fake_claude(**reply))


@pytest.mark.parametrize("status", [401, 429, 500, 529])
def test_ai_errors_mean_unavailable(status):
    with pytest.raises(reader.ReaderUnavailable):
        reader.claude_reader("the text", fake_claude(status=status))


def test_a_saved_reading_is_reused(conn, monkeypatch):
    calls, reading = [], pdfs.printed(demo_cases()[0].invoice, 1)
    monkeypatch.setattr(reader, "claude_reader", lambda text: calls.append(text) or reading)
    assert reader.saved_or_new(b"pdf", "t") == reader.saved_or_new(b"pdf", "t") == reading
    assert len(calls) == 1
    monkeypatch.setattr(reader, "PROMPT", "a new prompt")
    reader.saved_or_new(b"pdf", "t")
    assert len(calls) == 2


# --- Wording ------------------------------------------------------------------

def test_main_example_is_explained_in_one_sentence():
    issues = [Issue(code="OVER_ORDERED", sku="B", expected="3", actual="4"),
              Issue(code="OVER_DELIVERED", sku="B", expected="3", actual="4")]
    assert explain(issues) == ["Item B: billed for 4, but only 3 were ordered and delivered."]


def test_different_limits_stay_as_two_sentences():
    issues = [Issue(code="OVER_ORDERED", sku="B", expected="3", actual="4"),
              Issue(code="OVER_DELIVERED", sku="B", expected="2", actual="4")]
    assert len(explain(issues)) == 2


# --- value_in_text: Sree writes -------------------------------------------------

@pytest.mark.sree
@pytest.mark.parametrize("value, text, expected", [
    ("4", "Qty 4 at £40.00", True), ("4", "Qty 14 at £40.00", False), ("4", "Rate 4.50", False),
    ("4", "Code X4", False), ("4", "We sent 4.", True), ("4", "4", True),
    ("£40.00", "at £40.00 each", True), ("40.00", "at £40.00 each", True),
    ("200.00", "Total £1,200.00", False), ("£1,200", "Total £1,200.00", False),
    ("INV-10", "INV-1042", False), ("A4", "PAP-A4", False), ("PAP", "PAP-A4", False),
    ("PAP-A4", "(code PAP-A4)", True), ("PO-2003", "order PO-2003:", True),
    ("Harbour Paper Co", "From Harbour\n  Paper Co", True), ("4.00", "4x00", False), ("", "anything", False),
])
def test_value_in_text(value, text, expected):
    assert verify.value_in_text(value, text) is expected


@pytest.mark.sree
def test_every_practice_pdf_passes_the_text_check(cases):
    for case in cases:
        layout = pdfs.layout_for(case.case_id)
        text = reader.extract_text(pdfs.draw(case.invoice, layout))
        assert verify.check_against_text(pdfs.printed(case.invoice, layout), text) == [], case.case_id
