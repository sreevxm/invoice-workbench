import importlib.util
import json
import re
from html.parser import HTMLParser

import config

spec = importlib.util.spec_from_file_location("build_page", config.ROOT / "case-study" / "build.py")
build_page = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_page)


def words(html):
    body = re.sub(r"(?s)<head>.*?</head>", "", html)
    return re.sub(r"<[^>]+>", " ", body).split()


def method(false_approvals, right_reason=20):
    return {"false_approvals": false_approvals, "faulty": 24, "false_approval_rate": 0, "false_alarms": 2,
            "healthy": 16, "right_reason": right_reason, "seconds_per_invoice": 3.4,
            "dollars_per_invoice": 0.0123, "invoices": []}


RESULTS = {"sealed": {"model": "test-model", "date": "2030-01-02", "reading_accuracy": {"fields_right": 611, "fields": 640},
                      "methods": {"totals_only": method(9, None), "ai_only": method(3, None), "this_tool": method(1)}},
           "friend": None}


def test_nothing_is_invented_before_the_tests_run():
    page = build_page.build({})
    assert page.count("<td>Not measured yet</td>") == 15 and page.count("<dd>Not measured yet</dd>") == 3
    assert "It has not run yet." in page and "{{" not in page


def test_numbers_come_from_the_results():
    page = build_page.build(RESULTS)
    for text in ("9 of 24", "3 of 24", "1 of 24", "2 of 16", "20 of 24", "Not recorded", "3.4 seconds",
                 "$0.012", "611 of 640", "test-model"):
        assert text in page
    assert page.count("Not measured yet") == 2  # the friend's invoices and the user test


def test_the_saved_page_is_up_to_date():
    results = json.loads(build_page.RESULTS.read_text()) if build_page.RESULTS.exists() else {}
    assert (config.ROOT / "case-study" / "index.html").read_text() == build_page.build(results)


def test_page_is_short_and_every_picture_exists_and_is_described():
    page = build_page.build(RESULTS)
    assert len(words(page)) <= 900

    class Images(HTMLParser):
        found = []

        def handle_starttag(self, tag, attrs):
            if tag == "img":
                self.found.append(dict(attrs))
    Images().feed(page)
    assert len(Images.found) == 7
    for image in Images.found:
        assert (config.ROOT / "case-study" / image["src"]).exists() and len(image["alt"]) > 20


def test_a_tie_with_ai_only_is_said_plainly():
    assert "tied" not in build_page.build({}) and "tied" not in build_page.build(RESULTS)
    methods = {**RESULTS["sealed"]["methods"], "ai_only": method(1, None)}
    assert "tied" in build_page.build({"sealed": {**RESULTS["sealed"], "methods": methods}})
