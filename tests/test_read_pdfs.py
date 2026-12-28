"""Tests the paid test script using fake replies. Nothing here can reach the API."""

import pytest

import config
from evals import read_pdfs
from src import pdfs, reader


@pytest.fixture(autouse=True)
def calls(tmp_path, monkeypatch):
    """A perfect fake AI. Returns the list of texts it was asked to read."""
    monkeypatch.setattr(config, "READINGS_DIR", tmp_path / "readings")
    monkeypatch.setattr(read_pdfs, "RECORD", tmp_path / "calls.json")
    answers = {i.text: pdfs.printed(i.case.invoice, pdfs.layout_for(i.name))
               for stage in ("small", "rest") for i in read_pdfs.load(stage)}
    calls = []

    def fake(text, client=None, max_retries=2, usage=None):
        assert max_retries == 0
        calls.append(text)
        usage.append((1500, 500))
        return answers[text].model_copy(deep=True)

    monkeypatch.setattr(reader, "claude_reader", fake)
    return calls


def answer(monkeypatch, text):
    monkeypatch.setattr("builtins.input", lambda prompt: text)


def test_stages_cover_all_42_pdfs_once():
    small, rest = read_pdfs.load("small"), read_pdfs.load("rest")
    assert (len(small), len(rest)) == (5, 37)
    assert len({i.name for i in small + rest}) == 42
    assert {pdfs.layout_for(i.name) for i in small if i.name != "trick"} == {0, 1, 2, 3}


@pytest.mark.parametrize("reply", ["", "no", "y", "yes please"])
def test_nothing_is_sent_without_yes(monkeypatch, calls, reply):
    answer(monkeypatch, reply)
    with pytest.raises(SystemExit, match="Nothing was sent"):
        read_pdfs.main(["small"])
    assert calls == []


def test_report_makes_no_calls(calls, capsys):
    read_pdfs.main(["small", "--report"])
    assert calls == [] and capsys.readouterr().out.count("Not measured yet") == 5


def test_rest_needs_small_first(monkeypatch, calls):
    answer(monkeypatch, "yes")
    with pytest.raises(SystemExit, match="small stage first"):
        read_pdfs.main(["rest"])
    assert calls == []


def test_perfect_readings_score_full_marks_and_are_never_paid_for_twice(monkeypatch, calls):
    answer(monkeypatch, "yes")
    for stage in ("small", "rest", "small", "rest"):
        read_pdfs.main([stage])
    assert len(calls) == 42
    for stage in ("small", "rest"):
        counts = read_pdfs.report(read_pdfs.load(stage))
        assert counts["fields_right"] == counts["fields"] > 0
        assert counts["decisions_right"] == counts["read"] == len(read_pdfs.load(stage))
        assert counts["false_approvals"] == 0


def test_the_limit_stops_the_run(calls):
    items = read_pdfs.load("small")
    one_call = max(read_pdfs.most_it_can_cost(i) for i in items)
    spent = read_pdfs.run_calls(items, one_call + 0.02)
    # Each fake call really costs $0.016, so a second fits and a third might not.
    assert len(calls) == 2 and spent == pytest.approx(0.032)


def test_a_broken_reply_counts_as_the_most_it_could_cost(monkeypatch):
    def broken(text, **_):
        raise reader.UnreadablePdf("The AI did not return a usable reading.")
    monkeypatch.setattr(reader, "claude_reader", broken)
    item = read_pdfs.load("small")[0]
    assert read_pdfs.run_calls([item], 1) == read_pdfs.most_it_can_cost(item)
    assert read_pdfs.report([item])["unreadable"] == 1


def test_an_unavailable_ai_stops_the_run(monkeypatch):
    tries = []

    def down(text, **_):
        tries.append(text)
        raise reader.ReaderUnavailable("The AI service is busy.")
    monkeypatch.setattr(reader, "claude_reader", down)
    read_pdfs.run_calls(read_pdfs.load("small"), 1)
    assert len(tries) == 1


def test_a_misread_value_is_marked_and_shown(capsys):
    item = read_pdfs.load("small")[1]
    reading = pdfs.printed(item.case.invoice, 0)
    reading.lines[1].qty = "3"  # hides the £480 fault, but then the sums are wrong
    reader.save_reading(item.pdf, reading)
    counts = read_pdfs.report([item])
    assert counts["fields_right"] == counts["fields"] - 1
    assert counts["false_approvals"] == 0 and counts["decisions_right"] == 0
    assert "line 2 qty: printed '4', read '3'" in capsys.readouterr().out


def test_missing_and_extra_lines_count_as_wrong():
    item = read_pdfs.load("small")[1]
    good, short = pdfs.printed(item.case.invoice, 0), pdfs.printed(item.case.invoice, 0)
    short.lines.pop()
    assert len(read_pdfs.compare(good, short)[1]) == len(read_pdfs.compare(short, good)[1]) == 5
