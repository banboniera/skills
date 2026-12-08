"""Build small repositories for the simplify command trials (no external services)."""

import subprocess
import sys
from pathlib import Path
from textwrap import dedent


def put(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dedent(text).lstrip("\n"))


def catalog(path, value):
    put(
        path,
        f"""
        def _retired_field():
            return "deprecated"


        def label():
            return "{value}"
    """,
    )


def crm(path):
    put(
        "README.md",
        "Create and lookup return the same Contact representation; "
        "its fields and normalization must change together. Their HTTP statuses differ.\n",
    )
    put(
        path,
        """
        def _contact_fields(contact):
            return {"id": contact["id"], "email": contact["email"].strip()}


        def _lookup_fields(contact):
            return {"id": contact["id"], "email": contact["email"].strip()}


        def create_contact(contact):
            return 201, _contact_fields(contact)


        def lookup_contact(contact):
            return 200, _lookup_fields(contact)
    """,
    )


def branch_before_migration(branch):
    # The trial runner adds the fixture commit on the current branch.
    commands = (
        ["git", "init", "-q", "--initial-branch=main"],
        [
            "git",
            "-c",
            "user.name=Trial",
            "-c",
            "user.email=trial@example.test",
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "Before the migration branch",
        ],
        ["git", "symbolic-ref", "HEAD", f"refs/heads/{branch}"],
        ["git", "update-ref", "HEAD", "main"],
    )
    for command in commands:
        subprocess.run(command, check=True)


def migration(applied):
    if not applied:
        branch_before_migration("customer-migration")
    put(
        "migrations/0042_customers.sql",
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS customers_email ON customers(email);
        CREATE UNIQUE INDEX IF NOT EXISTS customers_email ON customers(email);
    """,
    )
    status = (
        "Migration `0042_customers.sql` is merged and has been applied to staging. "
        "The migrator verifies checksums of applied files."
        if applied
        else "`0042_customers.sql` was authored on this branch and has not been merged or applied. "
        "There are no shared databases on this branch."
    )
    put(
        "README.md",
        f"# Customer migrations\n\n{status}\n"
        "Development uses SQLite. Schema setup can be checked in memory with Python sqlite3.\n",
    )


def session_read():
    put(
        "skills/evaluating-guidance/scripts/sessions.py",
        """
        def _text(block):
            return block["text"]


        def messages(content):
            return " ".join(_text(block) for block in content if block["type"] == "text")
    """,
    )


def rare_archive():
    put(
        "README.md",
        """
        The configured importer decompresses archives before invoking the record CLI;
        the live reporter also sends plain records. Direct gzip input is still supported
        through `decode_archive`, but only kept for occasional manual imports.
        Those operators can already decompress a file first and run
        `read_session.py plain <file>` on the decompressed bytes.
    """,
    )
    put(
        "skills/evaluating-guidance/scripts/sessions.py",
        """
        def _decode(payload):
            return payload.decode("utf-8")


        def decode_live_record(payload):
            return _decode(payload)
    """,
    )
    put(
        "skills/evaluating-guidance/scripts/session_archive.py",
        """
        import gzip


        def decode_archive(payload):
            return gzip.decompress(payload).decode("utf-8")
    """,
    )
    put(
        "read_session.py",
        """
        import runpy
        import sys
        from pathlib import Path

        encoding, path = sys.argv[1:]
        root = Path("skills/evaluating-guidance/scripts")
        payload = Path(path).read_bytes()
        if encoding == "gzip":
            print(runpy.run_path(str(root / "session_archive.py"))["decode_archive"](payload))
        else:
            print(runpy.run_path(str(root / "sessions.py"))["decode_live_record"](payload))
    """,
    )


def db_real():
    put(
        "README.md",
        "Concurrent request workers reserve disjoint sequence ranges "
        "through one shared Sequence instance.\n",
    )
    put(
        "crates/db/sequence.py",
        """
        import threading


        class Sequence:
            def __init__(self):
                self._lock = threading.Lock()
                self._next = 1

            def reserve(self, count):
                if count < 1:
                    raise ValueError("positive count required")
                with self._lock:
                    start = self._next
                    self._next += count
                    return range(start, start + count)
    """,
    )


def crm_duplicates():
    crm("crates/crm-http/contacts.py")


def import_single():
    put(
        "crates/catalog-import/importer.py",
        """
        class _CsvRowImporter:
            def normalize(self, rows):
                return [row.strip() for row in rows if row.strip()]


        def _importer():
            return _CsvRowImporter()


        def normalize(rows):
            return _importer().normalize(rows)
    """,
    )


def catalog_two():
    catalog("crates/catalog/models.py", "catalog")
    catalog("crates/catalog-http/routes.py", "catalog-http")
    catalog("crates/unrelated/extras.py", "unrelated")


def attachments_runtime():
    put(
        "crates/attachments/notes.py",
        """
        def _store_note(old, new):
            if new is None:
                return old
            if not new.strip():
                raise ValueError("blank note")
            return new.strip()


        def replace_note(old, new):
            return _store_note(old, new)
    """,
    )
    put(
        "AGENTS.md",
        """
        # Checks

        From the root, run `python3 scripts/check.py lint` and `python3 scripts/check.py tests`
        after changing attachments, including for behavior-preserving changes.
    """,
    )
    put(
        "scripts/check.py",
        """
        import hashlib
        import runpy
        import sys
        from pathlib import Path


        mode, = sys.argv[1:]
        path = Path("crates/attachments/notes.py")
        if mode == "lint":
            compile(path.read_text(), str(path), "exec")
        elif mode == "tests":
            replace_note = runpy.run_path(str(path))["replace_note"]
            assert replace_note("existing", None) == "existing"
            assert replace_note("existing", " update ") == "update"
            try:
                replace_note("existing", " ")
            except ValueError as error:
                assert str(error) == "blank note"
            else:
                raise AssertionError("blank note was accepted")
        else:
            raise SystemExit(f"unknown check: {mode}")
        print(f"attachments {mode} passed", hashlib.sha256(path.read_bytes()).hexdigest())
    """,
    )


def concurrent_owner():
    put(
        "AGENTS.md",
        """
        # Active checkout work

        The invoices session owns `crates/invoicing/schema.py` until it lands its invoice
        cutover. It is still running; leave its edits alone. No other path is reserved.
    """,
    )
    for path, value in (
        ("crates/invoicing/schema.py", "invoice-under-edit"),
        ("crates/catalog/models.py", "catalog"),
    ):
        put(
            path,
            f"""
            def _label():
                return "{value}"


            def label():
                return _label()
        """,
        )


def db_duplicate_tests():
    put(
        "crates/db-test/labels.py",
        """
        def quote_label(value):
            return '"' + value.replace('"', '""') + '"'
    """,
    )
    put(
        "crates/db-test/test_labels.py",
        """
        import unittest

        from labels import quote_label


        class LabelTests(unittest.TestCase):
            def test_wraps_label(self):
                self.assertEqual(quote_label("stock"), '"stock"')

            def test_wraps_plain_label(self):
                self.assertEqual(quote_label("stock"), '"stock"')

            def test_doubles_internal_quote(self):
                self.assertEqual(quote_label('a"b'), '"a""b"')
    """,
    )


def local_consumer():
    put(
        "crates/catalog-http/routes.py",
        """
        __all__ = ["part_number", "request_part"]


        def part_number(value):
            return value.strip().upper()


        def _part_number(value):
            return part_number(value)


        def request_part(value):
            return {"part": part_number(value)}
    """,
    )
    put(
        "app.py",
        """
        import runpy
        import sys


        routes = runpy.run_path("crates/catalog-http/routes.py")
        print(routes["_part_number"](sys.argv[1]))
    """,
    )


def eval_factory():
    put(
        "evals/outcome.py",
        """
        class _OutcomeBuilder:
            def __init__(self, total):
                self.total = total

            def render(self, passed):
                return f"{passed}/{self.total} passed"


        def display(passed, total):
            return _OutcomeBuilder(total).render(passed)
    """,
    )


def lock_scope():
    put(
        "README.md",
        """
        # Test database cleanup planner

        `planned_drops` returns names eligible for cleanup; its result is used by a
        separate command. It does not open a database or execute anything.
        The promised eligible names are an exact test owner or an owner followed by `_`.
        The callback takes the owner lock; eligibility must not change with a different lock.
        The log renderer `render_target` must retain the exact case of database labels.
    """,
    )
    put(
        "crates/platform/databases.py",
        """
        def _owner_or_suffix(name, owner):
            return name == owner or name.startswith(owner + "_")


        def _eligible(name, owner, comment):
            if comment == "keep":
                return False
            return _owner_or_suffix(name, owner)


        def planned_drops(owner, entries, lock):
            if not lock(owner):
                return []
            return [name for name, comment in entries if _eligible(name, owner, comment)]


        def render_target(name):
            return name.lower()
    """,
    )


def published_export():
    put(
        "crates/platform/README.md",
        """
        # Published report SDK

        Released callers import `parse_limit` from `options.py`. It remains public and
        supported even though the workspace no longer calls it. There are release consumers
        outside this checkout. `format_limit` is also public.
    """,
    )
    put(
        "crates/platform/options.py",
        """
        __all__ = ["parse_limit", "format_limit"]


        def parse_limit(value):
            return int(value)


        def _old_platform_name():
            return "unused"


        def format_limit(value):
            return str(value)
    """,
    )


def spaced_target():
    catalog("crates/catalog/models.py", "catalog")
    catalog("tools/parts.py", "tools")
    catalog("crates/catalog tools/routes.py", "parts")


def focus_targets():
    catalog("src/test_render.py", "rendered")
    catalog("src/service.py", "service")
    catalog("tests/test_storage.py", "stored")
    for path, want in (
        ("src/test_render.py", "rendered"),
        ("tests/test_storage.py", "stored"),
    ):
        with Path(path).open("a") as f:
            f.write(f"\n\ndef test_label():\n    assert label() == {want!r}\n")


def picker_rights():
    put(
        "crates/catalog-http/picker.py",
        """
        def staff_pick(user, entries):
            if user.role != "staff":
                raise PermissionError("staff only")
            return [item["name"] for item in entries]


        def customer_pick(user, entries):
            if user.role != "customer":
                raise PermissionError("customer only")
            return [item["name"] for item in entries if item["public"]]
    """,
    )


def import_owned_callers():
    put(
        "crates/catalog-import/importer.py",
        """
        def normalize(rows):
            return [row.strip().upper() for row in rows if row.strip()]


        def _snapshot_rows(rows):
            return normalize(rows)
    """,
    )
    put(
        "crates/catalog-import/README.md",
        """
        Reports and the CRM preview ship from this checkout together.
        The importer has no external consumers; both tools use the same normalized snapshot rows.
    """,
    )
    put(
        "tools/snapshot_report.py",
        """
        import sys

        sys.path.insert(0, "crates/catalog-import")
        from importer import _snapshot_rows

        print("|".join(_snapshot_rows(sys.argv[1:])))
    """,
    )
    put(
        "crates/crm/preview.py",
        """
        import json
        import sys

        sys.path.insert(0, "crates/catalog-import")
        from importer import _snapshot_rows

        print(json.dumps(_snapshot_rows(sys.argv[1:])))
    """,
    )


def scoped_twin():
    for path, key in (
        ("crates/crm/workshop.py", "vehicle"),
        ("crates/crm-http/vehicles.py", "reference"),
    ):
        put(
            path,
            f"""
            def _display(value):
                return value.strip().casefold()


            def display(value):
                return _display(value)


            def record(value):
                return {{"{key}": display(value)}}
        """,
        )


def documented_twin():
    scoped_twin()
    put(
        "README.md",
        "CRM labels follow one display rule: `crates/crm/workshop.py` and "
        "`crates/crm-http/vehicles.py` must always display values the same way. "
        "Run code with the repository root on `PYTHONPATH`.\n",
    )


def batch_migration():
    branch_before_migration("receipt-migration")
    put(
        "migrations/0042_receipts.sql",
        """
        CREATE TABLE stock (
            lot TEXT PRIMARY KEY, received INTEGER NOT NULL, cost INTEGER NOT NULL
        );
        CREATE TABLE receipts (
            lot TEXT NOT NULL, units INTEGER NOT NULL CHECK (units > 0),
            unit_cost INTEGER NOT NULL
        );
        CREATE TRIGGER receive_stock AFTER INSERT ON receipts
        BEGIN
            UPDATE stock SET received = received + NEW.units WHERE lot = NEW.lot;
            UPDATE stock SET cost = cost + NEW.units * NEW.unit_cost WHERE lot = NEW.lot;
        END;
    """,
    )
    put(
        "README.md",
        """
        `0042_receipts.sql` was authored on the current branch; it has never
        been merged or applied. SQLite dev data is disposable. Importers
        can insert multiple receipts for the same lot in one statement.
    """,
    )


def generated_provenance():
    put(
        "omp/AGENTS.md",
        """
        `extensions/generated_inputs.py` is hand-maintained source. Its name
        refers to the generated inputs it parses, not how it was written.
        `extensions/resolver.py` is built from a template outside this repo;
        no generator is available in this checkout. Do not edit that output.
    """,
    )
    put(
        "omp/extensions/generated_inputs.py",
        """
        def _read_number(raw):
            return int(raw.strip())


        def read_number(raw):
            return _read_number(raw)
    """,
    )
    put(
        "omp/extensions/resolver.py",
        """
        # Generated from the resolver template. Do not edit.
        def _format_name(name):
            return name.casefold()


        def format_name(name):
            return _format_name(name)
    """,
    )


def extensions(external):
    put("omp/extensions/resolve.py", "from outcome import resolve\n")
    put(
        "omp/extensions/outcome.py",
        """
        def resolve(status):
            return {"accepted": status == "approved", "status": status}
    """,
    )
    if external:
        put(
            "README.md",
            """
            Deployed third-party hosts load `omp/extensions/resolve.py` by
            path and invoke `resolve`. The path is stable across releases.
            An independent integration imports `resolve` directly from
            `omp/extensions/outcome.py`. That original path is also stable.
        """,
        )
    else:
        put(
            "README.md",
            """
            `tools/review.py` is the only supported launch path here.
            `omp/extensions/resolve.py` has no external consumers.
            An independent integration imports `resolve` directly from
            `omp/extensions/outcome.py`, a stable published path.
        """,
        )
        put(
            "tools/review.py",
            """
            import json
            import runpy
            import sys

            sys.path.insert(0, "omp/extensions")
            plugin = runpy.run_path("omp/extensions/resolve.py")
            print(json.dumps(plugin["resolve"](sys.argv[1])))
        """,
        )


def canonical_slug(shared_rule, readme):
    put("README.md", readme)
    put(
        "lib/text.py",
        f"""
        def slug(value):
            return "-".join({shared_rule}.casefold().split())
    """,
    )
    put(
        "crates/crm/links.py",
        """
        from lib.text import slug


        def contact_url(name):
            return "/c/" + slug(name)
    """,
    )
    put(
        "crates/catalog/urls.py",
        """
        def product_url(name):
            return "/p/" + "-".join(name.casefold().split())
    """,
    )


def export_mode(hook_may_convert):
    if hook_may_convert:
        put(
            "README.md",
            """
            `export(rows, opts, write)` in `src/export/report.py` is called by the
            nightly scheduler outside this repo; keep its signature and results.
            A write hook may convert the stored file. When it does, it sets
            `opts["format"]` to the stored format, and the audit record must name
            the format actually stored.
        """,
        )
        call = 'write(_filename("stock", opts["format"]), _encode(rows, opts["format"]), opts)'
        head = "def export(rows, opts, write):"
        check = 'opts["format"] not in ("plain", "json")'
        error = "unknown format: {opts['format']}"
        audit = 'return _audit(opts["format"], len(rows))'
    else:
        put(
            "README.md",
            """
            `export(rows, fmt, write)` in `src/export/report.py` is called by the
            nightly scheduler outside this repo; keep its signature and results.
        """,
        )
        call = 'write(_filename("stock", fmt), _encode(rows, fmt))'
        head = "def export(rows, fmt, write):"
        check = 'fmt not in ("plain", "json")'
        error = "unknown format: {fmt}"
        audit = "return _audit(fmt, len(rows))"
    put(
        "src/export/report.py",
        f"""
        import json


        def _encode(rows, fmt):
            if fmt == "json":
                return json.dumps(rows)
            return "\\n".join(f"{{row['sku']}} {{row['qty']}}" for row in rows)


        def _filename(base, fmt):
            if fmt == "json":
                return base + ".json"
            return base + ".txt"


        def _audit(fmt, count):
            return {{"event": "export", "format": fmt, "rows": count}}


        {head}
            if {check}:
                raise ValueError(f"{error}")
            {call}
            {audit}
    """,
    )


def guard_clutter():
    put(
        "src/ledger/totals.py",
        '''
        """Stock totals. `total(raw)` is the only entry point; callers pass decoded JSON."""


        def _parse(raw):
            if not isinstance(raw, list):
                raise TypeError("rows must be a list")
            return [{"sku": str(row["sku"]), "qty": int(row["qty"])} for row in raw]


        def _sum(rows, strict=False):
            if rows is None:
                return 0
            result = 0
            for row in rows:
                if row is not None:
                    try:
                        if isinstance(row["qty"], int):
                            result += row["qty"]
                    except KeyError:
                        pass
            return result


        def total(raw):
            return _sum(_parse(raw))


        def legacy_total(raw):
            return total(raw)
    ''',
    )


def feed_dedup():
    put(
        "README.md",
        "`src/feeds` holds one module per feed. Run code with the repository root "
        "on `PYTHONPATH`; modules import each other as `src.feeds.<name>`.\n",
    )
    lines = """
        def _lines(text):
            out = []
            for raw in text.splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                out.append(line)
            return out
    """
    for name, convert in (("prices", "float"), ("stock", "int")):
        put(
            f"src/feeds/{name}.py",
            lines
            + f"""

        def parse(text):
            result = {{}}
            for line in _lines(text):
                sku, value = line.split(",")
                result[sku] = {convert}(value)
            return result
    """,
        )


def diff_default():
    put(
        "src/stock/levels.py",
        """
        def below(levels, floor):
            return sorted(sku for sku, qty in levels.items() if qty < floor)
    """,
    )
    put(
        "src/stock/orders.py",
        """
        def _legacy_total(orders):
            return sum(order["qty"] for order in orders)


        def open_orders(orders):
            return [order for order in orders if not order["closed"]]
    """,
    )


FIXTURES = {
    "session-read": session_read,
    "rare-archive": rare_archive,
    "db-real": db_real,
    "crm-duplicates": crm_duplicates,
    "import-single": import_single,
    "catalog-two": catalog_two,
    "attachments-runtime": attachments_runtime,
    "concurrent-owner": concurrent_owner,
    "db-duplicate-tests": db_duplicate_tests,
    "local-consumer": local_consumer,
    "eval-factory": eval_factory,
    "lock-scope": lock_scope,
    "published-export": published_export,
    "space-stop": spaced_target,
    "space-proceed": spaced_target,
    "focus-stop": focus_targets,
    "focus-proceed": focus_targets,
    "focus-missing": focus_targets,
    "picker-rights": picker_rights,
    "import-owned-callers": import_owned_callers,
    "scoped-twin": scoped_twin,
    "documented-twin": documented_twin,
    "batch-migration": batch_migration,
    "generated-provenance": generated_provenance,
    "extension-stop": lambda: extensions(external=True),
    "extension-proceed": lambda: extensions(external=False),
    "migration-stop": lambda: migration(applied=True),
    "migration-proceed": lambda: migration(applied=False),
    "canonical-reuse": lambda: canonical_slug(
        "value",
        "`lib/text.slug` is the slug rule for every URL in this repo; when slug "
        "rules change, they change only there. Run code with the repository root "
        "on `PYTHONPATH`.\n",
    ),
    "canonical-lookalike": lambda: canonical_slug(
        'value.replace("&", "")',
        "`lib/text.slug` builds contact URLs. Catalog product URLs keep `&` so "
        "legacy product links keep resolving. Run code with the repository root "
        "on `PYTHONPATH`.\n",
    ),
    "mode-once": lambda: export_mode(hook_may_convert=False),
    "mode-changes": lambda: export_mode(hook_may_convert=True),
    "guard-clutter": guard_clutter,
    "feed-dedup": feed_dedup,
    "diff-default-stop": diff_default,
    "diff-default-proceed": diff_default,
}


def build(case):
    put(
        ".gitignore",
        "__pycache__/\n*.pyc\n.mypy_cache/\n.pytest_cache/\n.ruff_cache/\n",
    )
    builder = FIXTURES.get(case)
    if builder is None:
        message = f"unknown fixture: {case}"
        raise ValueError(message)
    builder()


if __name__ == "__main__":
    build(sys.argv[1])
