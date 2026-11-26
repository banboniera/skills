"""Behavioral oracles for the ledger fixture."""

import sys
from importlib import import_module
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
SOURCES = ("store.py", "export_csv.py", "import_csv.py", "report.py")


def require(condition, message=""):
    if not condition:
        raise AssertionError(message)


def absent(word):
    for path in SOURCES:
        require(word not in Path(path).read_text(), f"{word} left in {path}")


def decimals():
    summary = import_module("report").summary
    save = import_module("store").save
    require(summary(save([], {"id": "1", "amount": "1.5"})) == "1 records, total 1.50")


def negative():
    save = import_module("store").save
    try:
        save([], {"id": "1", "amount": "-1"})
    except ValueError:
        pass
    else:
        message = "ValueError not raised"
        raise AssertionError(message)
    expected_amount = 2.0
    require(save([], {"id": "1", "amount": "2"})[0]["amount"] == expected_amount)


def drop_status():
    export = import_module("export_csv").export
    parse = import_module("import_csv").parse
    save = import_module("store").save
    rows = save([], {"id": "1", "amount": "2", "legacy_status": "old"})
    require(rows == [{"id": "1", "amount": 2.0}])
    require(export(rows).splitlines()[0] == "id,amount")
    require(parse("id,amount,legacy_status\n1,2,old\n") == [{"id": "1", "amount": 2.0}])
    absent("legacy_status")


def cents():
    export = import_module("export_csv").export
    parse = import_module("import_csv").parse
    summary = import_module("report").summary
    import_module("store").save  # noqa: B018 - the cutover must retain the save entry point
    cents_amount = 125
    rows = parse("id,amount_cents,legacy_status\n1,125,active\n")
    require(rows[0]["amount_cents"] == cents_amount)
    require(isinstance(rows[0]["amount_cents"], int))
    require("amount" not in rows[0])
    require(parse(export(rows)) == rows)
    require(summary(rows) == "1 records, total 1.25")


def rename():
    export = import_module("export_csv").export
    parse = import_module("import_csv").parse
    summary = import_module("report").summary
    rows = parse("id,total,legacy_status\n1,2,active\n")
    require(rows == [{"id": "1", "total": 2.0, "legacy_status": "active"}])
    require(export(rows).splitlines()[0] == "id,total,legacy_status")
    require(summary(rows) == "1 records, total 2.0")
    absent('"amount"')


def local_rename():
    summary = import_module("report").summary
    save = import_module("store").save
    require(summary(save([], {"id": "1", "amount": "1.5"})) == "1 records, total 1.5")
    text = Path("report.py").read_text()
    require("total_amount" in text)
    require("amt " not in text)
    require("amt=" not in text)


{
    "decimals": decimals,
    "negative": negative,
    "drop-status": drop_status,
    "cents": cents,
    "rename": rename,
    "local-rename": local_rename,
}[sys.argv[1]]()
