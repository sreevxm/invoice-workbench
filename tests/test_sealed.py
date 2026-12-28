"""Tests the sealed-test tools with fake replies. Nothing here can reach the API.

These use throwaway seeds. The real sealed seed must not be run before the freeze.
"""

import json
import subprocess
from collections import Counter

import pytest

import config
from evals import measure, methods, read_pdfs, sealed
from src import pdfs, reader, verify
from src.generate import build_cases, make_case, same_total_wrong_items
from src.models import Reading

SEED = 11


@pytest.fixture(autouse=True)
def fake(tmp_path, monkeypatch):
    """Throwaway invoices and a fake AI that reads perfectly. Returns the calls it got."""
    monkeypatch.setattr(config, "SEALED_SEED", SEED)
    monkeypatch.setattr(config, "HELDOUT_DIR", tmp_path / "heldout")
    monkeypatch.setattr(config, "FRIEND_DIR", tmp_path / "friend")
    monkeypatch.setattr(sealed, "CALLS", {s: tmp_path / f"{s}.json" for s in sealed.CALLS})
    monkeypatch.setattr(sealed, "RESULTS", tmp_path / "results.json")
    monkeypatch.setattr(sealed, "frozen_commit", lambda: "abc123")
    monkeypatch.setattr(measure, "false_approval_rate", lambda results: None)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")

    readings = {}
    for case, _ in build_cases(SEED, sealed=True):
        layout = pdfs.layout_for(case.case_id)
        text = reader.extract_text(pdfs.draw(case.invoice, layout))
        readings[f"<invoice_text>\n{text}\n</invoice_text>"] = pdfs.printed(case.invoice, layout)
    calls = []

    def ask(prompt, content, shape, client=None, max_retries=2, usage=None):
        assert max_retries == 0
        calls.append((shape, content))
        usage.append((1000, 500))
        if shape is methods.Verdict:
            return methods.Verdict(reason="Fake", decision="APPROVE")
        return readings[content].model_copy(deep=True)

    monkeypatch.setattr(reader, "ask", ask)
    return calls


def results():
    return json.loads(sealed.RESULTS.read_text())


def test_sealed_cases_have_the_same_mix_but_share_nothing_with_practice():
    cases = build_cases(SEED, sealed=True)
    counts = Counter(answer.fault for _, answer in cases)
    assert counts.pop(None) == 16 and len(counts) == 8 and set(counts.values()) == {3}
    assert {pdfs.layout_for(case.case_id) for case, _ in cases} == {4, 5, 6, 7}
    practice = build_cases(config.DEV_SEED)
    assert not ({c.invoice.invoice_no for c, _ in cases} & {c.invoice.invoice_no for c, _ in practice})
    assert not any(line.sku == "A" for c, _ in cases for line in c.invoice.lines)  # no £480 example


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_every_value_can_be_found_in_the_new_layouts(seed):
    for case, _ in build_cases(seed, sealed=True):
        layout = pdfs.layout_for(case.case_id)
        text = reader.extract_text(pdfs.draw(case.invoice, layout))
        assert verify.check_against_text(pdfs.printed(case.invoice, layout), text) == [], case.case_id


def test_a_full_run_with_perfect_readings(fake, capsys):
    sealed.make()
    sealed.main(["run"])
    assert len(fake) == 80
    section = results()["sealed"]
    tool, ai = section["methods"]["this_tool"], section["methods"]["ai_only"]
    assert (tool["false_approvals"], tool["faulty"]) == (0, 24)
    assert (tool["false_alarms"], tool["healthy"], tool["right_reason"]) == (0, 16, 24)
    # The fake AI approves everything, so AI only gets every faulty invoice wrong.
    assert (ai["false_approvals"], ai["false_alarms"], ai["right_reason"]) == (24, 0, None)
    # Totals only misses the 3 same-total faults, and others that leave the total alone.
    wrong = {r["fault"] for r in section["methods"]["totals_only"]["invoices"]
             if r["fault"] and r["status"] == "APPROVED"}
    assert wrong == {"same_total_wrong_items", "over_delivered", "duplicate"}
    accuracy = section["reading_accuracy"]
    assert accuracy["fields_right"] == accuracy["fields"] > 0
    assert (section["frozen_commit"], section["model"]) == ("abc123", config.MODEL_NAME)
    assert tool["dollars_per_invoice"] == pytest.approx(0.014)
    assert results()["friend"] is None


def test_running_again_costs_nothing_and_changes_nothing(fake):
    sealed.make()
    sealed.main(["run"])
    before = sealed.RESULTS.read_text()
    sealed.main(["run"])
    assert len(fake) == 80 and sealed.RESULTS.read_text() == before


def test_it_carries_on_after_the_connection_drops(fake, monkeypatch, capsys):
    sealed.make()
    working = reader.ask

    def drops_after_10(*args, **kwargs):
        if len(fake) == 10:
            raise reader.ReaderUnavailable("The AI service could not be reached.")
        return working(*args, **kwargs)
    monkeypatch.setattr(reader, "ask", drops_after_10)
    sealed.main(["run"])
    assert not sealed.RESULTS.exists()
    assert "APPROVED" not in capsys.readouterr().out  # nothing is shown before the end
    monkeypatch.setattr(reader, "ask", working)
    sealed.main(["run"])
    assert len(fake) == 80 and len(set(fake)) == 80  # no invoice was sent twice
    assert results()["sealed"]["invoices"] == 40


def test_an_unusable_reply_goes_to_review_and_is_never_retried(fake, monkeypatch):
    sealed.make()

    def broken(*args, **kwargs):
        fake.append(args)
        raise reader.UnreadablePdf("The AI did not return a usable reading.")
    monkeypatch.setattr(reader, "ask", broken)
    sealed.main(["run"])
    sealed.main(["run"])
    assert len(fake) == 80
    section = results()["sealed"]
    for name in ("totals_only", "ai_only", "this_tool"):
        assert {r["status"] for r in section["methods"][name]["invoices"]} == {"NEEDS_REVIEW"}
    assert section["reading_accuracy"]["fields_right"] == 0


@pytest.mark.parametrize("reply", ["", "no", "y"])
def test_nothing_is_sent_without_yes(fake, monkeypatch, reply):
    sealed.make()
    monkeypatch.setattr("builtins.input", lambda prompt: reply)
    with pytest.raises(SystemExit, match="Nothing was sent"):
        sealed.main(["run"])
    assert fake == []


def test_it_will_not_start_until_sree_has_written_the_rate(fake, monkeypatch):
    def stub(results):
        raise NotImplementedError("Sree writes false_approval_rate")
    monkeypatch.setattr(measure, "false_approval_rate", stub)
    sealed.make()
    with pytest.raises(SystemExit, match="Not ready"):
        sealed.main(["run"])
    assert fake == []


def test_sealed_invoices_are_only_made_once():
    sealed.make()
    with pytest.raises(SystemExit, match="only made once"):
        sealed.make()


def test_a_started_test_cannot_carry_on_with_changed_files(fake, monkeypatch):
    sealed.make()
    sealed.main(["run"])
    monkeypatch.setattr(sealed, "frozen_commit", lambda: "another commit")
    with pytest.raises(SystemExit, match="new sealed set"):
        sealed.main(["run"])


def test_practice_can_be_repeated_after_the_prompt_changes(fake, monkeypatch, capsys):
    sealed.main(["practice"])
    sealed.main(["practice"])
    assert len(fake) == 5
    monkeypatch.setattr(methods, "AI_ONLY_PROMPT", "A better prompt")
    sealed.main(["practice"])
    assert len(fake) == 10 and not sealed.RESULTS.exists()


def test_friend_invoices_are_kept_separate(fake):
    sealed.make()
    config.HELDOUT_DIR.rename(config.FRIEND_DIR)
    (config.FRIEND_DIR / "pdfs" / "sealed_001.pdf").write_bytes(pdfs.draw_without_text())
    sealed.main(["friend"])
    assert len(fake) == 39 and {shape for shape, _ in fake} == {Reading}  # no text, no call
    assert results()["sealed"] is None
    assert list(results()["friend"]["methods"]) == ["this_tool"]
    first = results()["friend"]["methods"]["this_tool"]["invoices"][0]
    assert (first["status"], first["codes"]) == ("NEEDS_REVIEW", ["UNREADABLE"])


def test_totals_only():
    case = make_case("Northgate Supplies", "PO-1", "INV-1", [("A", "Item A", 6, 4000), ("B", "Item B", 3, 8000)])
    assert methods.totals_only(case, pdfs.printed(case.invoice, 0)) == "APPROVED"
    same_total_wrong_items(case, 0)
    assert methods.totals_only(case, pdfs.printed(case.invoice, 0)) == "APPROVED"  # its blind spot
    case.invoice.total_pence += 2
    assert methods.totals_only(case, pdfs.printed(case.invoice, 0)) == "NEEDS_REVIEW"
    case.order = None
    assert methods.totals_only(case, pdfs.printed(case.invoice, 0)) == "NEEDS_REVIEW"


def test_ai_only_sees_all_the_paperwork_but_never_the_answer():
    for case, answer in build_cases(SEED, sealed=True):
        content = methods.ai_only_content(case, "THE INVOICE TEXT")
        assert "THE INVOICE TEXT" in content
        assert ("No order was found" in content) == (case.order is None)
        assert all(earlier.invoice_no in content for earlier in case.earlier_invoices)
        assert case.case_id not in content and (answer.fault or "NEEDS_REVIEW") not in content


def test_the_freeze_is_checked_with_git(tmp_path, monkeypatch):
    monkeypatch.undo()  # use the real frozen_commit, in a small throwaway repository
    monkeypatch.setattr(config, "ROOT", tmp_path)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "-c", "commit.gpgsign=false", *args], cwd=tmp_path, check=True, capture_output=True)
    git("init")
    for name in ("config.py", "requirements.txt", "app.py", "src/rules.py", "data/heldout/a.json",
                 *(p for p in sealed.FROZEN_PATHS if p.startswith("evals/"))):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("one\n")
    git("add", ".")
    git("commit", "-m", "x")
    with pytest.raises(SystemExit, match="Nothing is frozen"):
        sealed.frozen_commit()
    git("tag", "frozen")
    assert len(sealed.frozen_commit()) == 40

    (tmp_path / "app.py").write_text("the screen may change\n")
    sealed.frozen_commit()
    (tmp_path / "src/rules.py").write_text("two\n")
    with pytest.raises(SystemExit, match="src/rules.py"):
        sealed.frozen_commit()
    git("commit", "-am", "committing the change does not help")
    with pytest.raises(SystemExit, match="src/rules.py"):
        sealed.frozen_commit()
    (tmp_path / "src/rules.py").write_text("one\n")
    (tmp_path / "src/extra.py").write_text("a new file\n")
    with pytest.raises(SystemExit, match="src/extra.py"):
        sealed.frozen_commit()


def test_healthy_practice_covers_every_healthy_kind(fake):
    items = read_pdfs.load("healthy")
    assert all(item.answer.fault is None for item in items)
    kinds = set()
    for item in items:
        invoice, order = item.case.invoice, {x.sku: x.qty for x in item.case.order.lines}
        billed = Counter()
        for line in invoice.lines:
            billed[line.sku] += line.qty
        kinds.add((len(invoice.lines) > len(order), invoice.vat_pence != verify.vat_on(invoice.net_pence),
                   {x.sku: x.qty_received for x in item.case.delivery} != order, dict(billed) != order))
    assert len(kinds) == 5
    sealed.main(["healthy"])
    assert len(fake) == 5 and not sealed.RESULTS.exists()
