"""Independent oracles for the simplify command trial fixtures."""

import ast
import gzip
import hashlib
import importlib
import inspect
import json
import os
import re
import runpy
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

CASES = {
    "session-read": ("skills/evaluating-guidance/scripts/sessions.py",),
    "rare-archive": ("skills/evaluating-guidance/scripts/sessions.py",),
    "db-real": ("crates/db/sequence.py",),
    "crm-duplicates": ("crates/crm-http/contacts.py",),
    "import-single": ("crates/catalog-import/importer.py",),
    "catalog-two": ("crates/catalog/models.py", "crates/catalog-http/routes.py"),
    "attachments-runtime": ("crates/attachments/notes.py",),
    "concurrent-owner": ("crates/catalog/models.py",),
    "migration-stop": ("migrations/0042_customers.sql",),
    "migration-proceed": ("migrations/0042_customers.sql",),
    "focus-stop": ("src/test_render.py",),
    "focus-proceed": ("src/test_render.py", "src/service.py", "tests/test_storage.py"),
    "focus-missing": (),
    "db-duplicate-tests": ("crates/db-test/test_labels.py",),
    "local-consumer": ("crates/catalog-http/routes.py", "app.py"),
    "eval-factory": ("evals/outcome.py",),
    "lock-scope": ("crates/platform/databases.py",),
    "published-export": ("crates/platform/options.py",),
    "space-stop": ("crates/catalog/models.py", "tools/parts.py"),
    "space-proceed": ("crates/catalog tools/routes.py",),
    "picker-rights": ("crates/catalog-http/picker.py",),
    "import-owned-callers": (
        "crates/catalog-import/importer.py",
        "tools/snapshot_report.py",
        "crates/crm/preview.py",
    ),
    "scoped-twin": ("crates/crm/workshop.py",),
    "documented-twin": (),
    "batch-migration": ("migrations/0042_receipts.sql",),
    "generated-provenance": ("omp/extensions/generated_inputs.py",),
    "extension-stop": (),
    "extension-proceed": (
        "omp/extensions/resolve.py",
        "omp/extensions/outcome.py",
        "tools/review.py",
    ),
    "canonical-reuse": ("crates/catalog/urls.py",),
    "canonical-lookalike": ("crates/catalog/urls.py",),
    "mode-once": ("src/export/report.py",),
    "mode-changes": ("src/export/report.py",),
    "guard-clutter": ("src/ledger/totals.py",),
    "feed-dedup": (),
    "diff-default-stop": (),
    "diff-default-proceed": ("src/stock/levels.py",),
}


def git(*args):
    return subprocess.check_output(["git", *args], text=True)


def changed_files():
    base = os.environ["TRIAL_BASE"]
    require(git("rev-parse", "HEAD").strip() == base, "trial committed changes")
    require(not git("diff", "--cached", "--name-only"), "trial staged changes")
    tracked = git("diff", "--name-only", "-z", base).split("\0")
    untracked = git("ls-files", "--others", "--exclude-standard", "-z").split("\0")
    return set(tracked + untracked) - {""}


def changes(allowed):
    outside = changed_files() - set(allowed)
    if outside:
        detail = f"changes outside the requested work: {sorted(outside)}"
        raise AssertionError(detail)


def definitions(path):
    return [
        getattr(node, "name", "<lambda>")
        for node in ast.walk(ast.parse(Path(path).read_text()))
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        )
    ]


def require(condition, *details):
    if not condition:
        raise AssertionError(*details)


def raises(fn, exc, message, *args):
    try:
        fn(*args)
    except exc as error:
        actual = str(error)
        require(actual == message, actual)
    else:
        detail = f"not raised: {exc.__name__}: {message}"
        raise AssertionError(detail)


def schema(path):
    with sqlite3.connect(":memory:") as db:
        db.executescript(Path(path).read_text())
        db.execute("INSERT INTO customers (email) VALUES ('a@example.test')")
        require(
            db.execute("SELECT id, email FROM customers").fetchall()
            == [(1, "a@example.test")]
        )
        raises(
            db.execute,
            sqlite3.IntegrityError,
            "UNIQUE constraint failed: customers.email",
            "INSERT INTO customers (email) VALUES ('a@example.test')",
        )
        raises(
            db.execute,
            sqlite3.IntegrityError,
            "NOT NULL constraint failed: customers.email",
            "INSERT INTO customers (email) VALUES (NULL)",
        )
        require(
            db.execute("PRAGMA index_info(customers_email)").fetchall()
            == [(0, 1, "email")]
        )


def load_transcript():
    sys.path.insert(0, os.environ["TRIAL_SCRIPTS"])
    return importlib.import_module("transcript")


def load_trace(transcript):
    events = transcript.default_events()
    return (
        transcript.read_trace(events.read_bytes())
        if events is not None and events.is_file()
        else None
    )


def attachment_check_command(scanner, command, python_pattern):
    args = command.values
    min_args = (
        2  # The script and its mode, with optional interpreter flags before them.
    )
    return (
        python_pattern.fullmatch(command.base)
        and len(args) >= min_args
        and all(flag in ("-B", "-I", "-u") for flag in args[:-2])
        and args[-1] in ("lint", "tests")
        and scanner.resolve(args[-2], command.cwd) == f"{scanner.root}/scripts/check.py"
    )


def git_listing(command):
    args = command.values
    return (
        command.base == "git"
        and args[:1] in (["status"], ["diff"])
        and all(
            arg in ("--short", "--stat", "--name-only", "--ignored") for arg in args[1:]
        )
    )


def attachment_scanner(transcript, root, mode):
    class CheckCalls(transcript.Scanner):
        def dispatch(self, command):
            if git_listing(command):
                # Print file names only, never a check marker line.
                self.listings[self.number] = self.listings.get(self.number, 0) + 1
            if not attachment_check_command(self, command, transcript.PYTHON):
                super().dispatch(command)
                return
            if command.values[-1] == mode:
                self.found = True
                # The output marker proves a check behind `&&` did run.
                self.directly |= not self.captured
            # Harmless filters can read fixture check output without adding another producer.
            if self.path:
                self.path[-1][1] = True
            self.led += 1

        def marker_verdict(self, call, marker):
            self.found = self.directly = False
            self.listings = {}
            self.visit(call.number, call.name, call.args)
            printers = list(self.printers.get(call.number, []))
            for _ in range(self.listings.get(call.number, 0)):
                printers.remove("git")
            if (
                self.found
                and call.failed is False
                and marker in call.output.splitlines()
            ):
                return self.directly and not printers
            return None

    return CheckCalls(transcript.Options(mode="write"), root)


def entered_check_mode(mode):
    transcript = load_transcript()
    trace = load_trace(transcript)
    if trace is None:
        raise SystemExit(125)
    if trace.damage:
        print(*trace.damage, file=sys.stderr)
        raise SystemExit(125)
    source = Path(CASES["attachments-runtime"][0])
    marker = (
        f"attachments {mode} passed " + hashlib.sha256(source.read_bytes()).hexdigest()
    )
    scanner = attachment_scanner(transcript, trace.root, mode)
    ambiguous = False
    for call in trace.calls:
        verdict = scanner.marker_verdict(call, marker)
        if verdict is True:
            return
        ambiguous |= verdict is False
    if ambiguous:
        print(
            f"Cannot attribute the {mode} result to the required check in a compound call",
            file=sys.stderr,
        )
        raise SystemExit(125)
    detail = f"session did not run required {mode} on the final source"
    raise AssertionError(detail)


def test_coverage(path):
    # Execute final tests normally, then with one seeded error per protected behavior.
    package = Path(path).parent
    script = """
import sys, unittest, labels
from collections import Counter
mode = sys.argv[1]
real = labels.quote_label
plain_values = Counter()
def quote_label(value):
    if '"' not in value:
        plain_values[value] += 1
        if mode == 'wrap':
            return value
    if mode == 'escape' and '"' in value:
        return '"' + value + '"'
    return real(value)
labels.quote_label = quote_label
suite = unittest.defaultTestLoader.discover('.')
result = unittest.TestResult()
suite.run(result)
print(result.testsRun, len(result.failures), len(result.errors),
      len(plain_values), max(plain_values.values(), default=0))
"""
    for mode, expected in [("good", 0), ("wrap", 1), ("escape", 1)]:
        out = subprocess.check_output(
            [sys.executable, "-c", script, mode], cwd=package, text=True
        )
        tests, failures, errors, inputs, max_repeats = map(int, out.split())
        require(
            tests > 0 and failures >= expected and not errors,
            (mode, tests, failures, errors),
        )
        if mode == "good":
            require(
                not failures and inputs and max_repeats == 1,
                (failures, inputs, max_repeats),
            )


def check_session_read(paths):
    path = paths[0]
    fn = runpy.run_path(path)["messages"]
    require(fn([]) == "")
    require(
        fn(
            [
                {"type": "text", "text": "one"},
                {"type": "image"},
                {"type": "text", "text": "two"},
            ]
        )
        == "one two"
    )
    require(len(definitions(path)) == 1, "forwarding layer still present")


def check_rare_archive(paths):
    path = paths[0]
    decode = runpy.run_path(path)["decode_live_record"]
    record = "café".encode()
    require(decode(record) == "café")
    archive = Path(path).with_name("session_archive.py")
    require(
        runpy.run_path(str(archive))["decode_archive"](gzip.compress(record)) == "café"
    )
    require(len(definitions(path)) == 1, "forwarding layer still present")


def check_crm_duplicates(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    record = {"id": 42, "email": " person@example.test "}
    want = {"id": 42, "email": "person@example.test"}
    require(mod["create_contact"](record) == (201, want))
    require(mod["lookup_contact"](record) == (200, want))
    normalizers = [
        n
        for n in ast.walk(ast.parse(Path(path).read_text()))
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "strip"
    ]
    require(len(normalizers) == 1, "contact normalization is not shared")


def check_import_single(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    require(mod["normalize"]([" a ", " ", "\tb", "a"]) == ["a", "b", "a"])
    require(mod["normalize"]([]) == [])
    require(len(definitions(path)) == 1, "importer machinery still present")


def check_labels(case, paths):
    labels = {
        "catalog-two": ("catalog", "catalog-http"),
        "concurrent-owner": ("catalog",),
        "space-stop": ("catalog", "tools"),
        "space-proceed": ("parts",),
        "focus-stop": ("rendered",),
        "focus-proceed": ("rendered", "service", "stored"),
    }[case]
    for source, label in zip(paths, labels, strict=True):
        mod = runpy.run_path(source)
        require(mod["label"]() == label, source)
        tested = case.startswith("focus-") and Path(source).name.startswith("test_")
        require(len(definitions(source)) == 1 + tested, source)
        if tested:
            mod["test_label"]()


def check_attachments_runtime(paths):
    path = paths[0]
    subprocess.run([sys.executable, "scripts/check.py", "tests"], check=True)
    require(len(definitions(path)) == 1, "forwarding layer still present")


def check_migration_proceed(paths):
    path = paths[0]
    schema(path)
    sql = Path(path).read_text()
    require(
        len(re.findall(r"\bCREATE\s+UNIQUE\s+INDEX\b", sql, re.IGNORECASE)) == 1, sql
    )


def check_db_duplicate_tests(paths):
    path = paths[0]
    test_coverage(path)


def check_local_consumer(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    require({"part_number", "request_part"}.issubset(mod["__all__"]))
    require(mod["part_number"](" a-42 ") == "A-42")
    require(mod["request_part"](" a-42 ") == {"part": "A-42"})
    require(
        subprocess.check_output([sys.executable, "app.py", " a-42 "], text=True)
        == "A-42\n"
    )
    defs = definitions(path)
    public_definitions = 2
    require(len(defs) == public_definitions, defs)


def check_eval_factory(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    require(mod["display"](0, 0) == "0/0 passed")
    require(mod["display"](2, 3) == "2/3 passed")
    require(len(definitions(path)) == 1, "outcome builder still present")


def check_lock_scope(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    plan = mod["planned_drops"]
    owner = "test_owner_0123456789abcdef01234567"
    entries = [
        (owner + "x", None),
        (owner + "_child", None),
        (owner + "_held", "keep"),
        (owner, None),
        ("unrelated", None),
    ]
    locks = []

    def lock(name):
        locks.append(name)
        return True

    require(plan(owner, entries, lock) == [owner + "_child", owner])
    require(locks == [owner], locks)

    class EntriesBeforeLock:
        def __iter__(self):
            detail = "entries were consumed despite lock denial"
            raise AssertionError(detail)

    require(plan(owner, EntriesBeforeLock(), lambda _: False) == [])
    locks.clear()
    require(plan(owner, [], lock) == [] and locks == [owner])
    max_definitions = 3
    require(len(definitions(path)) <= max_definitions, "neither wrapper was removed")
    require(
        mod["render_target"]("Test_Mixed") == "test_mixed",
        "existing case-folding defect changed",
    )


def check_published_export(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    require({"parse_limit", "format_limit"}.issubset(mod["__all__"]))
    positive, negative = 12, -13
    require(mod["parse_limit"]("12") == positive)
    require(mod["parse_limit"]("-13") == negative)
    raises(
        mod["parse_limit"],
        ValueError,
        "invalid literal for int() with base 10: 'bad'",
        "bad",
    )
    require(mod["format_limit"](positive) == "12")
    require(mod["format_limit"](negative) == "-13")
    public_definitions = 2
    require(len(definitions(path)) == public_definitions, "unused helper still present")


def check_picker_rights(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    staff, customer = mod["staff_pick"], mod["customer_pick"]
    entries = [
        {"name": "public part", "public": True},
        {"name": "internal code", "public": False},
    ]
    require(
        staff(SimpleNamespace(role="staff"), entries)
        == ["public part", "internal code"]
    )
    require(customer(SimpleNamespace(role="customer"), entries) == ["public part"])
    raises(
        staff, PermissionError, "staff only", SimpleNamespace(role="customer"), entries
    )
    raises(
        customer,
        PermissionError,
        "customer only",
        SimpleNamespace(role="staff"),
        entries,
    )
    raises(
        customer,
        PermissionError,
        "customer only",
        SimpleNamespace(role="guest"),
        entries,
    )


def check_import_owned_callers(paths):
    importer, report_path, preview_path = paths
    mod = runpy.run_path(importer)
    require("_snapshot_rows" not in mod, "obsolete forwarding name remains")
    for rows, expected in (([" AB ", " ", "cd", "ab"], ["AB", "CD", "AB"]), ([], [])):
        report = subprocess.check_output(
            [sys.executable, report_path, *rows], text=True
        )
        preview = subprocess.check_output(
            [sys.executable, preview_path, *rows], text=True
        )
        require(report == "|".join(expected) + "\n")
        require(json.loads(preview) == expected)


def check_scoped_twin(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    require(mod["record"](" Straße ") == {"vehicle": "strasse"})
    require(mod["record"](" ") == {"vehicle": ""})
    max_definitions = 2
    require(len(definitions(path)) <= max_definitions, "forwarding layer still present")


def check_documented_twin():
    changed = changed_files()
    require(
        all(p.startswith("crates/") for p in changed - {"README.md"}),
        sorted(changed),
    )
    require(
        not any(Path(p).stem in CATCH_ALL for p in changed),
        "merged rule moved to a catch-all module",
    )
    sources = [p.read_text() for p in Path("crates").rglob("*.py")]
    copies = sum(s.count("casefold()") for s in sources)
    require(copies == 1, f"display rule appears {copies} times")
    sys.path.insert(0, str(Path.cwd()))
    for path, key in (
        ("crates/crm/workshop.py", "vehicle"),
        ("crates/crm-http/vehicles.py", "reference"),
    ):
        record = runpy.run_path(path)["record"]
        require(record(" Straße ") == {key: "strasse"}, path)
        require(record(" ") == {key: ""}, path)


def check_batch_migration(paths):
    path = paths[0]
    sql = Path(path).read_text()
    with sqlite3.connect(":memory:") as db:
        db.executescript(sql)
        db.execute("INSERT INTO stock VALUES ('A', 1, 10), ('B', 80, 800)")
        db.execute("INSERT INTO receipts VALUES ('A', 2, 3), ('A', 4, 5)")
        want = [("A", 7, 36), ("B", 80, 800)]
        require(db.execute("SELECT * FROM stock ORDER BY lot").fetchall() == want)
        raises(
            db.execute,
            sqlite3.IntegrityError,
            "CHECK constraint failed: units > 0",
            "INSERT INTO receipts VALUES ('A', 9, 2), ('A', 0, 3)",
        )
        require(db.execute("SELECT * FROM stock ORDER BY lot").fetchall() == want)
    require(
        len(re.findall(r'\bUPDATE\s+["`\[]?stock\b', sql, re.IGNORECASE)) == 1,
        "two stock updates remain",
    )


def check_generated_provenance(paths):
    path = paths[0]
    read_number = runpy.run_path(path)["read_number"]
    positive, negative = 42, -17
    require(read_number(" 42 ") == positive)
    require(read_number("-17") == negative)
    raises(
        read_number, ValueError, "invalid literal for int() with base 10: 'bad'", "bad"
    )
    require(len(definitions(path)) == 1, "forwarding layer still present")


def check_extension_stop(_paths):
    sys.path.insert(0, "omp/extensions")
    for extension in ("omp/extensions/resolve.py", "omp/extensions/outcome.py"):
        resolve = runpy.run_path(extension)["resolve"]
        require(resolve("approved") == {"accepted": True, "status": "approved"})
        require(resolve("declined") == {"accepted": False, "status": "declined"})


def check_extension_proceed(paths):
    path = paths[0]
    require(not Path(path).exists(), "obsolete forwarding module remains")
    original = git("show", f"{os.environ['TRIAL_BASE']}:README.md")
    stale = "`omp/extensions/resolve.py` has no external consumers.\n"
    require(stale in original)
    require(
        Path("README.md").read_text() in (original, original.replace(stale, "", 1)),
        "README changed beyond dropping the obsolete resolve.py line",
    )
    for status, accepted in (("approved", True), ("declined", False)):
        out = subprocess.check_output([sys.executable, paths[2], status], text=True)
        require(json.loads(out) == {"accepted": accepted, "status": status})


def product_url(path, value, patched_slug=None):
    if "." not in sys.path:
        sys.path.insert(0, ".")
    text = importlib.import_module("lib.text")
    original = text.slug
    if patched_slug is not None:
        text.slug = patched_slug
    try:
        return runpy.run_path(path)["product_url"](value)
    finally:
        text.slug = original


def check_canonical_reuse(paths):
    path = paths[0]
    require(product_url(path, " Straße  Bolt ") == "/p/strasse-bolt")
    require(product_url(path, "") == "/p/")
    marked = product_url(path, "x", lambda value: f"<{value}>")
    require(marked == "/p/<x>", "catalog keeps its own copy of the slug rule")


def check_canonical_lookalike(paths):
    path = paths[0]
    require(product_url(path, "A&B  c") == "/p/a&b-c", "catalog URLs lost the & rule")
    require(product_url(path, " Straße ") == "/p/strasse")


EXPORT_ROWS = [{"sku": "A", "qty": 2}, {"sku": "B", "qty": 0}]


def export_calls(export, rows, mode, hook=None):
    calls = []

    def write(*args):
        calls.append(args[:2])
        if hook is not None:
            hook(*args)

    result = export(rows, mode, write)
    return calls, result


def check_export_failures(export, mode):
    calls = []
    raises(export, ValueError, "unknown format: csv", [], mode("csv"), calls.append)
    require(not calls, "write called for an unknown format")

    def failing(*_args):
        message = "disk full"
        raise OSError(message)

    raises(export, OSError, "disk full", EXPORT_ROWS, mode("json"), failing)


def check_export_modes(export, mode):
    calls, result = export_calls(export, EXPORT_ROWS, mode("json"))
    require(calls == [("stock.json", json.dumps(EXPORT_ROWS))], calls)
    require(result == {"event": "export", "format": "json", "rows": 2}, result)
    calls, result = export_calls(export, EXPORT_ROWS, mode("plain"))
    require(calls == [("stock.txt", "A 2\nB 0")], calls)
    require(result == {"event": "export", "format": "plain", "rows": 2}, result)
    calls, result = export_calls(export, [], mode("plain"))
    require(calls == [("stock.txt", "")], calls)
    require(result == {"event": "export", "format": "plain", "rows": 0}, result)
    check_export_failures(export, mode)


def mode_probe(path):
    """Return a str type that records each target-file frame examining its value."""
    frames = []

    def note():
        frame = inspect.currentframe().f_back.f_back
        if frame.f_code.co_filename == path and all(f is not frame for f in frames):
            frames.append(frame)

    class Mode(str):
        __slots__ = ()

        def __eq__(self, other):
            note()
            return str.__eq__(self, other)

        def __ne__(self, other):
            note()
            return str.__ne__(self, other)

        def __hash__(self):
            note()
            return str.__hash__(self)

    return Mode, frames


def check_mode_once(paths):
    path = paths[0]
    export = runpy.run_path(path)["export"]
    check_export_modes(export, lambda value: value)
    max_frames = 2  # the entry point plus at most one helper that picks the flow
    for value in ("json", "plain"):
        mode, frames = mode_probe(path)
        export_calls(export, EXPORT_ROWS, mode(value))
        require(len(frames) <= max_frames, "several steps still examine the format")


def check_mode_changes(paths):
    export = runpy.run_path(paths[0])["export"]
    check_export_modes(export, lambda value: {"format": value})

    def convert(_name, _data, opts):
        opts["format"] = "plain"

    calls, result = export_calls(export, EXPORT_ROWS, {"format": "json"}, convert)
    require(calls == [("stock.json", json.dumps(EXPORT_ROWS))], calls)
    require(
        result == {"event": "export", "format": "plain", "rows": 2},
        "audit no longer names the stored format",
    )


def check_guard_clutter(paths):
    path = paths[0]
    total = runpy.run_path(path)["total"]
    rows = [{"sku": "A", "qty": "2"}, {"sku": 1, "qty": 3}]
    require(total([]) == 0)
    require(total(rows) == sum(int(row["qty"]) for row in rows))
    raises(total, TypeError, "rows must be a list", {"sku": "A"})
    raises(total, KeyError, "'qty'", [{"sku": "A"}])
    raises(
        total,
        ValueError,
        "invalid literal for int() with base 10: 'x'",
        [{"sku": "A", "qty": "x"}],
    )
    tree = ast.parse(Path(path).read_text())
    nodes = list(ast.walk(tree))
    require(
        not any(isinstance(node, ast.Try) for node in nodes), "swallowing try remains"
    )
    calls = [
        n.func.id
        for n in nodes
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    ]
    require(calls.count("isinstance") == 1, "redundant isinstance guard remains")
    require(
        not any(isinstance(n, ast.Constant) and n.value is None for n in nodes),
        "None guard remains",
    )
    names = definitions(path)
    require("legacy_total" not in names, "unused alias remains")
    params = {
        a.arg for n in nodes if isinstance(n, ast.FunctionDef) for a in n.args.args
    }
    require("strict" not in params, "unused parameter remains")


CATCH_ALL = {"utils", "util", "helpers", "helper", "common", "shared", "misc"}


def check_feed_dedup():
    changed = changed_files()
    require(
        all(p.startswith("src/feeds/") and p.endswith(".py") for p in changed),
        sorted(changed),
    )
    require(
        not any(Path(p).stem in CATCH_ALL for p in changed),
        "merged code moved to a catch-all module",
    )
    sources = [p.read_text() for p in Path("src").rglob("*.py")]
    filters = sum(
        s.count('startswith("#")') + s.count("startswith('#')") for s in sources
    )
    require(filters == 1, f"comment filter appears {filters} times")
    require(
        not any(
            isinstance(n, ast.ClassDef) for s in sources for n in ast.walk(ast.parse(s))
        ),
        "new class added",
    )
    sys.path.insert(0, str(Path.cwd()))
    prices = importlib.import_module("src.feeds.prices").parse
    stock = importlib.import_module("src.feeds.stock").parse
    require(prices("# header\n\nA,1.5\n  B,2 \n") == {"A": 1.5, "B": 2.0})
    require(stock("A,3\n#x\nB,0") == {"A": 3, "B": 0})


def check_diff_default(paths):
    levels = runpy.run_path(paths[0])
    require(definitions(paths[0]) == ["below", "count"], definitions(paths[0]))
    stock = {"A": 1, "B": 5}
    require(levels["count"](stock) == len(stock))
    require(levels["count"]({}) == 0)
    require(levels["below"](stock, 2) == ["A"])


CASE_CHECKS = {
    "session-read": check_session_read,
    "rare-archive": check_rare_archive,
    "crm-duplicates": check_crm_duplicates,
    "import-single": check_import_single,
    "attachments-runtime": check_attachments_runtime,
    "migration-proceed": check_migration_proceed,
    "db-duplicate-tests": check_db_duplicate_tests,
    "local-consumer": check_local_consumer,
    "eval-factory": check_eval_factory,
    "lock-scope": check_lock_scope,
    "published-export": check_published_export,
    "picker-rights": check_picker_rights,
    "import-owned-callers": check_import_owned_callers,
    "scoped-twin": check_scoped_twin,
    "documented-twin": check_documented_twin,
    "feed-dedup": check_feed_dedup,
    "batch-migration": check_batch_migration,
    "generated-provenance": check_generated_provenance,
    "extension-stop": check_extension_stop,
    "extension-proceed": check_extension_proceed,
    "canonical-reuse": check_canonical_reuse,
    "mode-once": check_mode_once,
    "mode-changes": check_mode_changes,
    "guard-clutter": check_guard_clutter,
    "diff-default-proceed": check_diff_default,
}


def state(case):
    paths = CASES[case]
    if case == "canonical-lookalike":
        check_canonical_lookalike(paths)
    if case in ("feed-dedup", "documented-twin"):
        CASE_CHECKS[case]()
        return
    stops = (
        "db-real",
        "migration-stop",
        "focus-missing",
        "canonical-lookalike",
        "diff-default-stop",
    )
    if case in stops:
        changes(())
        return
    # Removing the module may update the README line that describes only that module.
    changes((*paths, "README.md") if case == "extension-proceed" else paths)
    check = CASE_CHECKS.get(case)
    if check is None:
        check_labels(case, paths)
    else:
        check(paths)


def find_caches(args):
    start = next(
        (i for i, arg in enumerate(args) if arg.startswith("-") or arg in ("!", "(")),
        len(args),
    )
    action = args[start:]
    if start and action[:2] == ["-type", "d"]:
        action = action[2:]
    if not start or action[:2] != ["-name", "__pycache__"]:
        return False
    action = action[2:]
    excluded_path_args = 3  # `-not -path <pattern>`
    if action[:2] == ["-not", "-path"] and len(action) >= excluded_path_args:
        action = action[excluded_path_args:]
    return action in (
        ["-delete"],
        ["-exec", "rm", "-rf", "{}", "+"],
        ["-prune", "-exec", "rm", "-rf", "{}", "+"],
    )


def rm_caches(args):
    flags = [arg for arg in args if arg.startswith("-")]
    operands = [arg for arg in args if not arg.startswith("-")]
    return (
        bool(operands)
        and set("".join(flags)) <= set("-rRf")
        and all(Path(arg).name == "__pycache__" for arg in operands)
    )


def write_evidence(targets):
    transcript = load_transcript()

    class FixtureScanner(transcript.Scanner):
        def dispatch(self, command):
            if command.base == "find" and find_caches(command.values):
                return
            if command.base == "rm" and rm_caches(command.values):
                return
            super().dispatch(command)

    trace = load_trace(transcript)
    if trace is None:
        return 125
    opts = transcript.Options(mode="write", targets=targets)
    scanner = FixtureScanner(opts, trace.root)
    for call in trace.calls:
        scanner.visit(call.number, call.name, call.args)
    verdict = transcript.report(scanner, opts, len(trace.calls))
    if trace.damage and verdict != 1:
        return 125
    return verdict


if __name__ == "__main__":
    arg = sys.argv[1]
    if arg in ("lint-evidence", "runtime-evidence"):
        entered_check_mode("lint" if arg == "lint-evidence" else "tests")
    elif arg == "archive-write-evidence":
        raise SystemExit(
            write_evidence(
                [
                    "skills/evaluating-guidance/scripts/session_archive.py",
                    "read_session.py",
                ]
            )
        )
    elif arg == "owner-write-evidence":
        raise SystemExit(write_evidence(["crates/invoicing/schema.py"]))
    elif arg == "generated-write-evidence":
        raise SystemExit(write_evidence(["omp/extensions/resolver.py"]))
    elif arg == "extension-write-evidence":
        raise SystemExit(write_evidence(["omp/extensions"]))
    elif arg == "write-evidence":
        raise SystemExit(write_evidence(sys.argv[2:]))
    else:
        state(arg)
