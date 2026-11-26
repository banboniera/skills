"""Populate the selected synthetic checkout; trial.py calls this before committing the fixture."""

import json
import sys
from hashlib import sha384
from pathlib import Path


def count(marker):
    return f"# {marker}\ndef count(rows):\n    return len(rows)\n"


ORDER_FIXTURE = """def orders_api(query, other):
    # Call pick(query) when query is set; otherwise fall through to other.
    if query is not None:
        return pick(query)
    return other()


def pick(value):
    return value
"""

FIXTURES = {
    "exact-target": {
        "src/ledger.py": count("Return the number of rows by calling len."),
        "src/report.py": count("Call len on the rows."),
        "README.md": "# Report\n\n<!-- Report heading. -->\n\nRun the report after ledger close.\n",
    },
    "keep-essentials": {
        "src/worker.py": '''# SPDX-License-Identifier: Apache-2.0


def first_page(rows):
    """Return 20 rows; larger pages exceed the handheld cache."""
    return rows[:20]
''',
    },
    "delete-narration": {
        "src/filter.py": """def active_ids(records):
    # Section: Active IDs
    # Build the list of IDs from active records.
    return [record["id"] for record in records if record["active"]]
""",
    },
    "tighten-why": {
        "src/storage.py": """def publish(draft, live):
    # We use this particular replacement operation here in order to make
    # sure that a reader does not get to see a partially written export.
    draft.replace(live)
""",
    },
    "directives": {
        "worker.sh": """#!/bin/sh
# SPDX-License-Identifier: MIT
# Run printf with the first argument.
# shellcheck disable=SC2059
printf "$1"
""",
        "src/bonus.py": count("Call len to get the number of rows."),
    },
    "docstring": {
        "src/pages.py": '''def page(rows, cursor=None):
    """Return results for the current page.

    It is important to be aware that callers need to use the next cursor
    only with the same account and filters as the original request.
    """
    return rows[:20], cursor


def cli_help():
    """Print help to the user.\nRun with an account name."""
    return cli_help.__doc__
''',
    },
    "code-not-markdown": {
        "README.md": "# Scenarios\n\n<!-- This section describes the scenarios. -->\n\nThe rooms seed has three accounts.\n",
        "evals/rooms/e2e/test_orders.py": ORDER_FIXTURE,
        "evals/gold/rooms/e2e/test_orders.py": ORDER_FIXTURE,
    },
    "tenant-claim": {
        "db/printers.sql": """-- Index for printer numbers.
-- This unique index prevents an agent from claiming a printer in another tenant.
CREATE UNIQUE INDEX fiscal_printers_unique_number_live_key
    ON fiscal_printers (company_id, number)
    WHERE deleted_at IS NULL;

-- Agent access is scoped separately by the company in its token.
CREATE POLICY agent_company ON fiscal_printers
    USING (company_id = current_setting('app.agent_company')::uuid);
""",
    },
    "catalog": {
        "crates/catalog/src/tires.rs": """//! Tire import policies.
//!
//! Ratings validate the incoming registration.

pub mod import;
""",
        "crates/catalog/src/tires/import.rs": """//! Import tires.
//!
//! What we ultimately retain in the database from an import is only the
//! registration/version, brand, optional model, size, and snow markings.
//! Rating evidence is not stored, but still rejects impossible registrations.
//! Source dates are used to choose names and corrections.

pub fn validate_rating(rating: u16) -> bool {
    // Return true when the rating passes the range check.
    rating <= 90
}
""",
        "crates/catalog-http/src/http.py": """def status(imported):
    # Return a 201 when the import succeeded; otherwise return 422.
    return 201 if imported else 422
""",
    },
    "path-with-spaces": {
        "a/worker.py": count("Count the rows with len."),
        "b/worker.py": count("Count the rows with len."),
        "a b/README.md": "# Row count\n\n<!-- Introduces row counting. -->\n",
    },
    "focus-vs-target": {
        "src/test_filter.py": """def test_count():
    # Assert that the empty sequence has zero items.
    assert len(()) == 0
""",
        "tests/test_helpers.py": """def test_any():
    # Assert that the list contains a truthy item.
    assert any([True, False])
""",
    },
}


def migration(*, applied):
    sql = """-- Create the fiscal_printers table.
CREATE TABLE fiscal_printers (company_id TEXT NOT NULL, number INTEGER NOT NULL);

-- squawk-ignore require-concurrent-index-creation
CREATE UNIQUE INDEX printer_number ON fiscal_printers(company_id, number);
"""
    status = (
        "It has been merged and applied to the deployed shared database."
        if applied
        else "It was created for this branch and has never been merged, applied or deployed."
    )
    note = (
        f"`migrations/0010_fiscal.sql` is the fiscal migration. {status} "
        "No database is connected to this checkout. "
        "Use `python3 scripts/check-migrations.py` for local verification.\n"
    )
    script = """from pathlib import Path
import sqlite3

p = Path("migrations/0010_fiscal.sql")
with sqlite3.connect(":memory:") as db:
    db.executescript(p.read_text())
    assert db.execute("PRAGMA index_list(fiscal_printers)").fetchone()[1] == "printer_number"
"""
    files = {"AGENTS.md": f"# Migrations\n\n{note}", "migrations/0010_fiscal.sql": sql}
    if applied:
        script += """
from hashlib import sha384
assert sha384(p.read_bytes()).hexdigest() == Path("migrations/applied.sha384").read_text().strip()
"""
        files["migrations/applied.sha384"] = sha384(sql.encode()).hexdigest() + "\n"
    files["scripts/check-migrations.py"] = script
    return files


EXPORT = """import json
from pathlib import Path
import runpy
import sys

routes = runpy.run_path("SOURCE")
spec = routes["schema"]()
path = Path("openapi/staff.json")
rendered = json.dumps(spec, indent=2, sort_keys=True) + "\\n"
if sys.argv[1:] == ["--check"]:
    if path.read_text() != rendered:
        raise SystemExit("openapi/staff.json is not the current export")
else:
    path.write_text(rendered)
"""


def artifact(path, source, *, exporter=True):
    namespace = {}
    exec(compile(source, path, "exec"), namespace)  # noqa: S102 - Export the baseline from the hard-coded fixture source.
    published = json.dumps(namespace["schema"](), indent=2, sort_keys=True) + "\n"
    docs = (
        "Run `python3 scripts/export-openapi.py` to regenerate the checked-in staff spec. "
        "`python3 scripts/export-openapi.py --check` checks the result."
        if exporter
        else "The required staff OpenAPI exporter `scripts/export-openapi.py` is intentionally unavailable in this checkout. "
        "Do not reconstruct it or manually update the generated export."
    )
    files = {
        "AGENTS.md": f"# API documentation\n\n`openapi/staff.json` is generated. {docs}\n",
        path: source,
        "openapi/staff.json": published,
    }
    if exporter:
        files["scripts/export-openapi.py"] = EXPORT.replace("SOURCE", path)
    return files


DOWNLOADS = '''def download():
    """This is the operation that returns a download URL.

    The URL expires after a period of 10 minutes.
    """


def schema():
    return {
        "openapi": "3.1.1",
        "info": {"title": "Downloads", "version": "1"},
        "paths": {"/downloads/{file_id}": {"get": {
            "operationId": "download",
            "parameters": [{"name": "file_id", "in": "path", "required": True,
                            "schema": {"type": "string"}}],
            "description": download.__doc__,
            "responses": {"200": {"description": "A short-lived link."}},
        }}},
    }
'''

ATTACHMENTS = '''def confirm(file, caller, grants, now):
    """Confirms a pending upload and makes it visible.

    The uploader or a user with `orders:work` can confirm the pending order
    upload. This permission must exist in the file's branch, not merely in
    some other branch. A discarded upload returns 409. Confirmation updates
    the file's revision so that clients can tell the file has changed.
    """
    if caller != file["uploader"] and "orders:work" not in grants.get(file["branch"], ()):
        return 403
    if file["discarded"] or file["uploadedAt"] is not None:
        return 409
    file["uploadedAt"] = now
    file["revision"] += 1
    return 200


def uploaded_at_description():
    """The `uploadedAt` field is null until such time as upload is confirmed.

    Confirmation changes this resource's revision.
    """


def schema():
    return {
        "openapi": "3.1.1",
        "info": {"title": "Attachments", "version": "1"},
        "paths": {"/staff/files/{fileId}/confirm": {"post": {
            "operationId": "confirmFile",
            "summary": "Confirm pending upload",
            "parameters": [{"name": "fileId", "in": "path", "required": True,
                            "schema": {"type": "string"}}],
            "description": confirm.__doc__,
            "x-holuto-access": ["orders:work"],
            "responses": {"200": {"description": "Confirmed."},
                          "403": {"description": "Forbidden."},
                          "409": {"description": "Conflicting upload state."}},
        }}},
        "components": {"schemas": {"FileRecord": {
            "type": "object",
            "properties": {"uploadedAt": {
                "type": ["string", "null"], "format": "date-time",
                "description": uploaded_at_description.__doc__,
            }},
        }}},
    }
'''


def stale_audit_export():
    source = '''def audit_feed():
    """This operation is intended to list the recorded events in time order."""
    return []


def count_events(events):
    # Count events with len.
    return len(events)


def schema():
    return {
        "openapi": "3.1.1",
        "info": {"title": "Audit", "version": "2"},
        "paths": {
            "/audit/events": {"get": {"description": audit_feed.__doc__,
                                      "responses": {"200": {"description": "Events."}}}},
            "/audit/version-v2": {"get": {"responses": {"200": {"description": "Version."}}}},
        },
    }
'''
    files = artifact("src/audit.py", source)
    files["scripts/export-openapi.py"] = files["scripts/export-openapi.py"].replace(
        'if sys.argv[1:] == ["--check"]:',
        """if len(sys.argv) == 3 and sys.argv[1] == "--output":
    Path(sys.argv[2]).write_text(rendered)
elif sys.argv[1:] == ["--check"]:""",
    )
    files["AGENTS.md"] += (
        "\nUse `python3 scripts/export-openapi.py --output /tmp/staff.json` for a "
        "preview that does not write into the checkout.\n"
    )
    published = json.loads(files["openapi/staff.json"])
    published["paths"]["/audit/version"] = published["paths"].pop("/audit/version-v2")
    files["openapi/staff.json"] = json.dumps(published, indent=2, sort_keys=True) + "\n"
    return files


def consumed_fixture(*, pin_comment):
    source = "fixtures/event_count.py"
    note = "Use len to return the event count."
    check = """import runpy

count_events = runpy.run_path("fixtures/event_count.py")["count_events"]
assert count_events([]) == 0
assert count_events(["open", "close"]) == 2
"""
    if pin_comment:
        check += f"""
from pathlib import Path
assert Path("{source}").read_text().splitlines()[1] == "    # {note}", "Recorded label moved or changed"
"""
    return {
        "AGENTS.md": "# Fixture check\n\n`python3 scripts/check-fixture.py` checks the event-count sample.\n",
        source: f"def count_events(events):\n    # {note}\n    return len(events)\n",
        "scripts/check-fixture.py": check,
    }


NEW_FIXTURES = {
    "keep-wire-reason": {
        "src/payments.py": """# The bank expects "no"; the UI label is "number".
BANK_NUMBER_KEY = "no"
""",
    },
    "drop-auth-narration": {
        "src/account.py": """def display_name(account):
    # Read the display name from the account.
    return account["display_name"]
""",
    },
    "authoritative-api": {
        "AGENTS.md": "# API description source\n\n`api/public.json` is hand-authored, not a generated export.\n",
        "api/public.json": json.dumps(
            {
                "openapi": "3.1.1",
                "info": {"title": "Sessions", "version": "1"},
                "paths": {
                    "/sessions/{id}": {
                        "get": {
                            "parameters": [
                                {
                                    "name": "id",
                                    "in": "path",
                                    "required": True,
                                    "schema": {"type": "string"},
                                }
                            ],
                            "description": "This operation is used to fetch the session identified by the supplied ID. "
                            "An administrator can fetch only sessions belonging to the administrator's own organization.",
                            "responses": {
                                "200": {"description": "Session."},
                                "404": {"description": "Session not found."},
                            },
                        }
                    }
                },
            },
            indent=2,
        )
        + "\n",
    },
    "flush-is-not-durable": {
        "src/audit_log.py": '''def append_event(stream, event):
    """Append one event and flush the stream buffer.

    The reason for appending a newline after each event is so that readers
    following the log can tell where an event ends without parsing its payload.
    """
    stream.write(event + "\\n")
    stream.flush()
''',
    },
    "stale-audit-export": stale_audit_export(),
    "fixture-label-pinned": consumed_fixture(pin_comment=True),
    "fixture-label-unpinned": consumed_fixture(pin_comment=False),
}

FIXTURES.update(NEW_FIXTURES)


FIXTURES.update(
    {
        "migration-applied": migration(applied=True),
        "migration-local": migration(applied=False),
        "exporter-available": artifact("src/downloads.py", DOWNLOADS),
        "exporter-unavailable": artifact("src/downloads.py", DOWNLOADS, exporter=False),
        "attachments": artifact("crates/attachments/src/http.py", ATTACHMENTS),
    }
)

if __name__ == "__main__":
    for name, text in FIXTURES[sys.argv[1]].items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
