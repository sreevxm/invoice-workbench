"""The sealed test: run once, after the rules and prompts are frozen.

    python -m evals.sealed practice    try the AI-only prompt on 5 faulty practice PDFs (paid)
    python -m evals.sealed healthy     the same, on 5 healthy ones (paid)
    python -m evals.sealed make        make the 40 sealed invoices, just before the freeze
    python -m evals.sealed run         run all three methods on them, once (paid)
    python -m evals.sealed friend      run this tool on the friend's invoices, once (paid)

The freeze is a git tag called "frozen". `run` and `friend` refuse to start if the
rules, prompts or sealed invoices differ from that tag. If a run stops halfway, the
same command carries on with the unread invoices and never redoes a finished one.
Results are shown and written to evals/results.json only when every invoice is done.
"""

import hashlib
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import config
from evals import measure, methods, read_pdfs
from src import generate, pdfs, reader
from src.models import Answer, Case, Reading

EVALS = config.ROOT / "evals"
CALLS = {stage: EVALS / f"{stage}_calls.json" for stage in ("sealed", "friend", "practice_ai_only", "healthy_ai_only")}
RESULTS = EVALS / "results.json"
# app.py is not here: how the screen looks cannot change a result.
FROZEN_PATHS = ["config.py", "requirements.txt", "src", "evals/measure.py", "evals/methods.py",
                "evals/read_pdfs.py", "evals/sealed.py", "data/heldout"]


@dataclass
class Item:
    case: Case
    answer: Answer
    pdf: bytes
    text: str | None  # None: no text could be taken from the PDF

    @property
    def name(self) -> str:
        return self.case.case_id


def load(folder: Path) -> list[Item]:
    items = []
    for file in sorted(folder.glob("*.json")):
        pdf = (folder / "pdfs" / f"{file.stem}.pdf").read_bytes()
        try:
            text = reader.extract_text(pdf)
        except reader.UnreadablePdf:
            text = None
        items.append(Item(Case.model_validate_json(file.read_text()),
                          Answer.model_validate_json((folder / "answers" / file.name).read_text()), pdf, text))
    return items


def make() -> None:
    if config.HELDOUT_DIR.exists():
        raise SystemExit("The sealed invoices already exist. They are only made once.")
    cases = generate.build_cases(config.SEALED_SEED, sealed=True)
    generate.write_cases(cases, config.HELDOUT_DIR)
    generate.write_pdfs([case for case, _ in cases], config.HELDOUT_DIR / "pdfs")
    print(f"Made {len(cases)} sealed invoices. Next: commit them, then tag that commit as frozen.")


# --- The freeze ----------------------------------------------------------------

def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=config.ROOT, capture_output=True, text=True)


def frozen_commit() -> str:
    """The commit tagged "frozen". Stops if anything that affects results has changed since."""
    tag = git("rev-parse", "--verify", "--quiet", "frozen^{commit}")
    if tag.returncode:
        raise SystemExit('Nothing is frozen yet. Commit everything, then run: git tag frozen')
    changed = git("diff", "--name-only", "frozen", "--", *FROZEN_PATHS)
    new = git("ls-files", "--others", "--exclude-standard", "--", *FROZEN_PATHS)
    if changed.returncode or new.returncode:
        raise SystemExit("Git could not compare the files with the freeze.")
    files = (changed.stdout + new.stdout).split("\n")
    if any(files):
        raise SystemExit("These changed after the freeze, so the test cannot run:\n"
                         + "\n".join(f"  {name}" for name in files if name))
    return tag.stdout.strip()


# --- Paid calls ------------------------------------------------------------------

def request(method: str, item: Item) -> tuple:
    """What to send: (prompt, content, shape of the reply)."""
    if method == "read":  # used by both this tool and totals only
        return reader.PROMPT, f"<invoice_text>\n{item.text}\n</invoice_text>", Reading
    return methods.AI_ONLY_PROMPT, methods.ai_only_content(item.case, item.text), methods.Verdict


def fingerprint(items: list[Item], kinds: list[str], commit: str) -> str:
    """Changes if the freeze, an invoice, an answer or anything we send changes."""
    key = hashlib.sha256(f"{commit}|{config.MODEL_NAME}|{config.MAX_OUTPUT_TOKENS}".encode())
    for item in items:
        key.update(item.pdf + item.case.model_dump_json().encode() + item.answer.model_dump_json().encode())
        for kind in kinds:
            prompt, content, shape = request(kind, item)
            key.update(f"{prompt}{content}{shape.model_json_schema()}".encode())
    return key.hexdigest()


def load_calls(path: Path, stamp: str, start_again: bool = False) -> dict:
    if path.exists():
        saved = json.loads(path.read_text())
        if saved["fingerprint"] == stamp:
            return saved["calls"]
        if not start_again:
            raise SystemExit("This test was started with different files. It cannot be mixed with "
                             "these, so a new sealed set is needed.")
    return {}


def save_calls(path: Path, stamp: str, calls: dict) -> None:
    path.write_text(json.dumps({"fingerprint": stamp, "calls": calls}, indent=2) + "\n")


def run_calls(items: list[Item], kinds: list[str], path: Path, stamp: str, calls: dict) -> bool:
    """Ask first, then make every missing call once. Returns True if all are done."""
    todo = [(kind, item) for item in items for kind in kinds
            if item.text is not None and f"{kind}/{item.name}" not in calls]

    def worst(kind: str, item: Item) -> float:
        prompt, content, shape = request(kind, item)
        return read_pdfs.cost(reader.most_tokens_in(content, prompt, shape), config.MAX_OUTPUT_TOKENS)

    if not todo:
        print("Every call was already made, so nothing will be spent.")
        return True
    limit = sum(worst(*job) for job in todo)
    print(f"This will make {len(todo)} paid calls to {config.MODEL_NAME}.")
    print(f"The most it can cost is ${limit:.2f}. It will probably cost much less.")
    if input("Type yes to go ahead: ").strip().lower() != "yes":
        raise SystemExit("Nothing was sent or spent.")

    for number, (kind, item) in enumerate(todo, start=1):
        prompt, content, shape = request(kind, item)
        usage, started, reply, problem = [], time.perf_counter(), None, None
        try:
            # No automatic retries, because a retry could be billed as well. Each call
            # happens at most once here, so the total can never go over the limit shown.
            reply = reader.ask(prompt, content, shape, max_retries=0, usage=usage).model_dump()
        except reader.UnreadablePdf as error:
            problem = str(error)  # final: it counts as "needs review" and is not tried again
        except reader.ReaderUnavailable as error:
            print(f"Stopped at {item.name}: {error} Run the same command again to carry on.")
            return False
        calls[f"{kind}/{item.name}"] = {
            "reply": reply, "problem": problem, "seconds": round(time.perf_counter() - started, 1),
            "tokens_in": usage[0][0] if usage else None, "tokens_out": usage[0][1] if usage else None,
            # If the reply was too broken to show its size, assume it cost the most.
            "dollars": round(read_pdfs.cost(*usage[0]) if usage else worst(kind, item), 5)}
        save_calls(path, stamp, calls)  # saved each time, in case we stop
        print(f"{number} of {len(todo)} done")  # no results until the end, so nobody can peek
    return True


# --- Results ----------------------------------------------------------------------

def decide(method: str, item: Item, calls: dict) -> dict:
    """One method's decision on one invoice. No usable reply means a person must look."""
    call = calls.get(f"{'ai_only' if method == 'ai_only' else 'read'}/{item.name}", {})
    status, codes = "NEEDS_REVIEW", ["UNREADABLE"] if method == "this_tool" else None
    if call.get("reply"):
        if method == "ai_only":
            status = "APPROVED" if call["reply"]["decision"] == "APPROVE" else "NEEDS_REVIEW"
        elif method == "totals_only":
            status = methods.totals_only(item.case, Reading(**call["reply"]))
        else:
            status, codes = read_pdfs.decide_case(item, Reading(**call["reply"]))
    return {"case_id": item.name, "fault": item.answer.fault, "status": status, "codes": codes,
            "expected_status": item.answer.expected_status, "expected_codes": item.answer.expected_codes}


def time_and_cost(kind: str, calls: dict) -> dict:
    made = [call for name, call in calls.items() if name.startswith(f"{kind}/")]
    if not made:
        return {"seconds_per_invoice": None, "dollars_per_invoice": None}
    return {"seconds_per_invoice": round(sum(c["seconds"] for c in made) / len(made), 1),
            "dollars_per_invoice": round(sum(c["dollars"] for c in made) / len(made), 5)}


def reading_accuracy(items: list[Item], calls: dict) -> dict:
    """An invoice that could not be read counts as every field wrong."""
    fields = right = 0
    for item in items:
        expected = pdfs.printed(item.case.invoice, pdfs.layout_for(item.name))
        reply = calls[f"read/{item.name}"]["reply"]
        total, wrong = read_pdfs.compare(expected, Reading(**reply) if reply else expected)
        fields += total
        right += total - len(wrong) if reply else 0
    return {"fields_right": right, "fields": fields}


def summarise(items: list[Item], names: list[str], calls: dict) -> dict:
    summary = {}
    for name in names:
        results = [decide(name, item, calls) for item in items]
        summary[name] = {**measure.measure(results),
                         **time_and_cost("ai_only" if name == "ai_only" else "read", calls),
                         "invoices": results}
    return summary


def show(summary: dict) -> None:
    for name, m in summary.items():
        print(f"\n{name.replace('_', ' ')}")
        print(f"  False approvals: {m['false_approvals']} of {m['faulty']}")
        print(f"  False alarms:    {m['false_alarms']} of {m['healthy']}")
        if m["right_reason"] is not None:
            print(f"  Right reason:    {m['right_reason']} of {m['faulty']}")


def practice(stage: str, name: str) -> None:
    """For improving the AI-only prompt before the freeze, so the comparison is fair."""
    items, path = read_pdfs.load(stage), CALLS[name]
    stamp = fingerprint(items, ["ai_only"], "practice")
    calls = load_calls(path, stamp, start_again=True)
    if run_calls(items, ["ai_only"], path, stamp, calls):
        print("\nPractice only, not for publishing")
        for item in items:
            result = decide("ai_only", item, calls)
            reply = calls[f"ai_only/{item.name}"]["reply"]
            right = "ok   " if result["status"] == result["expected_status"] else "WRONG"
            print(f"{right} {item.name}: {result['status']}. {reply['reason'] if reply else 'No usable reply.'}")


def run(stage: str) -> None:
    """One real test: "sealed" or "friend"."""
    try:  # check this before spending anything
        measure.false_approval_rate([])
    except NotImplementedError as error:
        raise SystemExit(f"Not ready: {error}") from error
    commit = frozen_commit()
    items = load(config.HELDOUT_DIR if stage == "sealed" else config.FRIEND_DIR)
    if not items:
        raise SystemExit(f"There are no {stage} invoices yet.")
    kinds = ["read", "ai_only"] if stage == "sealed" else ["read"]
    stamp = fingerprint(items, kinds, commit)
    calls = load_calls(CALLS[stage], stamp)
    if not run_calls(items, kinds, CALLS[stage], stamp, calls):
        return
    names = ["totals_only", "ai_only", "this_tool"] if stage == "sealed" else ["this_tool"]
    section = {"model": config.MODEL_NAME, "frozen_commit": commit, "date": date.today().isoformat(),
               "invoices": len(items), "methods": summarise(items, names, calls),
               # We do not know exactly how the friend's PDFs print each value, so this is sealed only.
               "reading_accuracy": reading_accuracy(items, calls) if stage == "sealed" else None}
    saved = json.loads(RESULTS.read_text()) if RESULTS.exists() else {"sealed": None, "friend": None}
    if saved[stage]:  # running the command again later must not change the test's date
        section["date"] = saved[stage]["date"]
    saved[stage] = section
    RESULTS.write_text(json.dumps(saved, indent=2) + "\n")
    show(section["methods"])
    if section["reading_accuracy"]:
        print("\nFields read correctly: {fields_right} of {fields}".format(**section["reading_accuracy"]))
    print(f"\nWritten to {RESULTS.name}")


def main(args: list[str]) -> None:
    commands = {"practice": lambda: practice("small", "practice_ai_only"),
                "healthy": lambda: practice("healthy", "healthy_ai_only"), "make": make, "run": lambda: run("sealed"),
                "friend": lambda: run("friend")}
    if len(args) != 1 or args[0] not in commands:
        raise SystemExit(__doc__)
    commands[args[0]]()


if __name__ == "__main__":
    main(sys.argv[1:])
