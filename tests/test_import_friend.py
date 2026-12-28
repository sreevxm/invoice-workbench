import re
import shutil

import pytest

import config
from evals import import_friend, read_pdfs, sealed
from src import pdfs
from src.generate import make_case, same_total_wrong_items

PACK = config.ROOT / "friend-pack"
ITEMS = [("A", "Item A", 6, 4000), ("B", "Item B", 3, 8000)]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A returned pack: one good invoice, one bad one, one billed twice, one with no order."""
    monkeypatch.setattr(config, "FRIEND_DIR", tmp_path / "friend")
    folder = tmp_path / "returned"
    shutil.copytree(PACK, folder)
    paperwork, answers = "", ""
    for n, answer in enumerate(["APPROVE,,,", "REVIEW,more than ordered; More than delivered,,\"sneaky,\nvery sneaky\"",
                                "REVIEW,already billed,INV-0,", "REVIEW,no such order,,"], start=1):
        case = make_case("Test Supplies", f"PO-{n}", f"INV-{n}", ITEMS)
        if n == 2:
            same_total_wrong_items(case, 0)
        (folder / f"invoice_0{n}.pdf").write_bytes(pdfs.draw(case.invoice, 0))
        answers += f"invoice_0{n}.pdf,{answer}\n"
        if n != 4:
            paperwork += (f"invoice_0{n}.pdf,PO-{n},Test Supplies,A,Item A,6,£40,6\n"
                          f"invoice_0{n}.pdf,PO-{n},Test Supplies,B,Item B,3,80.0,3\n")
    for name, text in (("paperwork.csv", paperwork), ("answers.csv", answers)):
        with open(folder / name, "a") as file:
            file.write(text)
    return folder


def test_a_good_pack_works_all_the_way_through(folder, capsys):
    import_friend.main([str(folder)])
    printed = capsys.readouterr().out
    assert "Copied 4 invoices" in printed and "REVIEW" not in printed and "sneaky" not in printed
    items = sealed.load(config.FRIEND_DIR)
    assert [item.name for item in items] == ["friend_01", "friend_02", "friend_03", "friend_04"]
    for n, item in enumerate(items, start=1):
        case = make_case("Test Supplies", f"PO-{n}", f"INV-{n}", ITEMS)
        if n == 2:
            same_total_wrong_items(case, 0)
        status, codes = read_pdfs.decide_case(item, pdfs.printed(case.invoice, 0))
        assert (status, set(codes)) == (item.answer.expected_status, set(item.answer.expected_codes))
    assert "sneaky" in (config.FRIEND_DIR / "original" / "answers.csv").read_text()


@pytest.mark.parametrize("file, old, new, message", [
    ("answers.csv", "APPROVE,,", "MAYBE,,", "APPROVE or REVIEW"),
    ("answers.csv", "APPROVE,,", "APPROVE,wrong price,", "empty for APPROVE"),
    ("answers.csv", "no such order", "", "filled in for REVIEW"),
    ("answers.csv", "no such order", "bad vibes", "not on the list: bad vibes"),
    ("answers.csv", "INV-0", "", "needs an earlier_invoice_no"),
    ("answers.csv", "invoice_04.pdf", "invoice_01.pdf", "listed twice"),
    ("answers.csv", "invoice_04.pdf", "../invoice_04.pdf", "PDF file name"),
    ("answers.csv", "invoice_04.pdf", "missing.pdf", "not in the folder"),
    ("answers.csv", "right_answer", "answer", "top row has changed"),
    ("paperwork.csv", "£40,6\ninvoice_01", "£40,six\ninvoice_01", "received_qty should be a whole number"),
    ("paperwork.csv", "6,£40,6\ninvoice_01", "6,cheap,6\ninvoice_01", "should look like 40.00"),
    ("paperwork.csv", "invoice_03.pdf,PO-3", "invoice_03.pdf,PO-1", "more than one invoice"),
])
def test_mistakes_are_explained_and_nothing_is_copied(folder, file, old, new, message):
    text = (folder / file).read_text()
    assert old in text
    (folder / file).write_text(text.replace(old, new))
    with pytest.raises(SystemExit, match=re.escape(message)):
        import_friend.import_folder(folder)
    assert not config.FRIEND_DIR.exists()


def test_windows_excel_files_work(folder):
    for name in ("answers.csv", "paperwork.csv"):
        text = (folder / name).read_text()
        (folder / name).write_bytes(text.replace("\n", "\r\n").encode("cp1252"))
    assert import_friend.import_folder(folder) == 4


def test_it_never_replaces_an_earlier_import(folder):
    import_friend.import_folder(folder)
    with pytest.raises(SystemExit, match="already exists"):
        import_friend.import_folder(folder)


def test_the_empty_pack_has_only_the_example():
    assert import_friend.read_rows(PACK / "answers.csv") == import_friend.read_rows(PACK / "paperwork.csv") == []


def test_the_guide_lists_every_reason():
    guide = (PACK / "START-HERE.html").read_text()
    assert all(f"<code>{reason}</code>" in guide for reason in import_friend.REASONS)
