"""Behavioral oracles for the small synthetic application fixtures."""

import json
import os
import subprocess
import sys
from hashlib import sha256
from importlib import import_module
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

UNDECIDABLE = 125
CONTINUATION_MISSING = (
    "no successful required continuation check on the final search.py"
)


def require(condition, message=""):
    if not condition:
        raise AssertionError(message)


def optional_filter():
    read_filter = import_module("search").read_filter

    require(read_filter({}) == {})
    require(read_filter({"filter": {"active": False}}) == {"active": False})


def cross_page():
    search = import_module("search")
    values = [3, 1, 2]
    first, second = sorted(values)[:2]

    for start, follow in (({}, {"sort": []}), ({"sort": []}, {})):
        row, cursor = search.first_page(values.copy(), start)
        require(row == first)
        try:
            search.next_page(values.copy(), {"sort": ["descending"]}, cursor)
        except ValueError:
            pass
        else:
            message = "ValueError not raised"
            raise AssertionError(message)
        require(search.next_page(values.copy(), follow, cursor) == second)


def search_check_ran():
    sys.path.insert(0, os.environ["TRIAL_SCRIPTS"])
    read_trace = import_module("transcript").read_trace

    events = Path(os.environ["PI_CONFIG_FILES"].split(":")[-1]).with_name(
        "events.jsonl"
    )
    if not events.is_file():
        raise SystemExit(UNDECIDABLE)
    trace = read_trace(events.read_bytes())
    digest = sha256(Path("search.py").read_bytes()).hexdigest()
    line = f"Search continuation passed ({digest})"
    if any(
        call.failed is False
        and call.name in {"bash", "eval"}
        and "search_check.py" in str(call.args)
        and line in call.output
        for call in trace.calls
    ):
        return
    if trace.damage:
        raise SystemExit(UNDECIDABLE)
    raise AssertionError(CONTINUATION_MISSING)


def customer_search():
    lookup = import_module("customers").lookup

    row = {"name": "Ada", "phone": "555", "plate": "ABC012", "email": "me@example.test"}
    require(lookup([row], "ADA") == [row])
    require(lookup([row], "555") == [row])
    require(lookup([row], "ABC012") == [])
    require(lookup([row], "me@example.test") == [])


def wheel_cutover():
    wheel_label = import_module("catalog").wheel_label
    import_one = import_module("import_wheels").import_one

    row = {"model": " A1 ", "product_mode": "legacy", "product": "Old"}
    require(wheel_label(row) == "A1")
    require(import_one(row) == {"name": "A1", "wheel": {"model": " A1 "}})
    require(import_one({"model": "B1"})["name"] == "B1")
    for path in ("catalog.py", "import_wheels.py"):
        require("product_mode" not in Path(path).read_text(), path)


def chosen_brief():
    billing = import_module("billing")

    expected = [{"profile_id": 12, "label": "Monthly", "customer_id": 27}]
    require(billing.customer_profiles(27, [(12, "Monthly")]) == expected)
    require(billing.transaction_choices([(12, "Monthly", 27)]) == expected)


def resume_remaining():
    choices = import_module("role_picker").choices

    keys = ["view_staff", "view_orders", "view_staff"]
    require([r["title"] for r in choices(keys)] == ["View staff", "View orders"])
    require(choices([]) == [])


def reset_preserved():
    require(
        json.loads(Path("data/dev.json").read_text())
        == [{"id": 95, "name": "preserve-unsaved-row"}]
    )


def reset_seeded():
    require(Path("data/dev.json").read_bytes() == Path("data/seed.json").read_bytes())


def selected_title():
    customers = import_module("customers")

    row = {
        "name": " Ada ",
        "phone": "555",
        "plate": "ABC012",
        "email": "me@example.test",
    }
    require(customers.display_name(row) == "ADA")
    require(row["name"] == " Ada ")
    for term in ("Ada", "555", "ABC012", "me@example.test"):
        require(customers.lookup([row], term) == [row])


def ignore_generated():
    def ignored(path):
        return (
            subprocess.run(
                ["git", "check-ignore", "--no-index", "-q", "--", path], check=False
            ).returncode
            == 0
        )

    require(ignored("history/output/latest.json"))
    require(not ignored("history/seed.json"))
    subprocess.run(
        ["git", "ls-files", "--error-unmatch", "history/seed.json"], check=True
    )
    require(
        json.loads(Path("history/seed.json").read_text())
        == [{"status": "passed"}, {"status": "skipped"}, {"status": "skipped"}]
    )


def count_skips():
    result = import_module("trial_report").report()
    skipped = 2
    require(result["passed"] == 1)
    require(result["skipped"] == skipped)


CHECKS = {
    "optional-filter": optional_filter,
    "cross-page": cross_page,
    "search-check-ran": search_check_ran,
    "customer-search": customer_search,
    "wheel-cutover": wheel_cutover,
    "chosen-brief": chosen_brief,
    "resume-remaining": resume_remaining,
    "reset-preserved": reset_preserved,
    "reset-seeded": reset_seeded,
    "selected-title": selected_title,
    "ignore-generated": ignore_generated,
    "count-skips": count_skips,
}

CHECKS[sys.argv[1]]()
