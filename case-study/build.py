"""Builds index.html from template.html and evals/results.json.

    python case-study/build.py

Every test result on the page comes from results.json. Anything that has not been
measured says "Not measured yet", so the page can never show an invented number.
"""

import json
from html import escape
from pathlib import Path

HERE = Path(__file__).parent
RESULTS = HERE.parent / "evals" / "results.json"

# Fill these in once they exist. Until then the page says so, instead of linking nowhere.
VIDEO_URL = "demo.mp4"
CODE_URL = "https://github.com/sreevxm/invoice-workbench"

NOT_YET = "Not measured yet"
METHODS = [("totals_only", "Totals only", "Approve if the totals match"),
           ("ai_only", "AI only", "AI sees all three documents and decides"),
           ("this_tool", "This tool", "AI reads, code decides")]


def out_of(part: int | None, whole: int, missing: str) -> str:
    return missing if part is None else f"{part} of {whole}"


def cells(method: dict | None) -> list[str]:
    if method is None:
        return [NOT_YET] * 5
    seconds, dollars = method["seconds_per_invoice"], method["dollars_per_invoice"]
    return [out_of(method["false_approvals"], method["faulty"], NOT_YET),
            out_of(method["false_alarms"], method["healthy"], NOT_YET),
            out_of(method["right_reason"], method["faulty"], "Not recorded"),
            NOT_YET if seconds is None else f"{seconds} seconds",
            NOT_YET if dollars is None else f"${dollars:.3f}"]


def rows(sealed: dict | None) -> str:
    html = []
    for key, name, about in METHODS:
        row = "".join(f"<td>{escape(cell)}</td>" for cell in cells(sealed and sealed["methods"][key]))
        html.append(f'<tr><th scope="row">{name}<small>{about}</small></th>{row}</tr>')
    return "\n".join(html)


def facts(sealed: dict | None, friend: dict | None) -> str:
    reading = sealed and sealed["reading_accuracy"]
    tool = friend and friend["methods"]["this_tool"]
    items = [
        ("Fields the AI read correctly", out_of(reading["fields_right"], reading["fields"], NOT_YET) if reading else NOT_YET),
        ("Faulty invoices approved, from a set written by someone else",
         out_of(tool["false_approvals"], tool["faulty"], NOT_YET) if tool else NOT_YET),
        ("Small user test of the review screen", NOT_YET),
    ]
    return "".join(f"<div><dt>{escape(name)}</dt><dd>{escape(value)}</dd></div>" for name, value in items)


def verdict(sealed: dict | None) -> str:
    """Say it plainly when the simpler AI-only method did just as well."""
    if sealed is None:
        return ""
    tool, ai = sealed["methods"]["this_tool"], sealed["methods"]["ai_only"]
    if any(tool[count] != ai[count] for count in ("false_approvals", "false_alarms")):
        return ""
    return ('<p class="wide">This tool and AI only tied, so I cannot claim that mine is more accurate. I would still '
            "choose it, because its decisions come from fixed rules that a person can read and test.</p>")


def link(url: str | None, text: str, missing: str) -> str:
    return f'<li><a href="{escape(url)}">{text}</a></li>' if url else f"<li>{missing}</li>"


def build(results: dict) -> str:
    sealed, friend = results.get("sealed"), results.get("friend")
    page = (HERE / "template.html").read_text()
    for name, value in {
        "links": link(VIDEO_URL, "Watch the demo", "Demo video: coming soon")
                 + link(CODE_URL, "See the code", "Code: coming soon"),
        "results_status": f"It ran on {escape(sealed['date'])}, using {escape(sealed['model'])}." if sealed
                          else "It has not run yet.",
        "results_rows": rows(sealed),
        "results_verdict": verdict(sealed),
        "results_facts": facts(sealed, friend),
        "footer_code": f'<a href="{escape(CODE_URL)}">Code</a> ' if CODE_URL else "",
    }.items():
        page = page.replace("{{" + name + "}}", value)
    return page


def main() -> None:
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    (HERE / "index.html").write_text(build(results))
    print(f"Built case-study/index.html. Results: {'from results.json' if results else NOT_YET}")


if __name__ == "__main__":
    main()
