"""Build the small stdlib-only repositories for the held-out /best cases.

Usage: python3 fixtures.py <case>   (run in the empty trial copy)
"""

import sqlite3
import subprocess
import sys
from pathlib import Path
from textwrap import dedent


def put(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dedent(text).lstrip("\n"))


# --- config: a hand-rolled TOML reader --------------------------------------


def config_repo():
    put("app/__init__.py", "")
    put(
        "app/config.py",
        '''
        """Load config.toml for the shop service."""

        from pathlib import Path


        def _strip_comment(line):
            return line.split("#", 1)[0].strip()


        def _parse_value(raw):
            if raw.startswith('"') and raw.endswith('"'):
                return raw[1:-1]
            if raw in ("true", "false"):
                return raw == "true"
            try:
                return int(raw)
            except ValueError:
                return float(raw)


        def load_config(path="config.toml"):
            config = {}
            section = config
            for line in Path(path).read_text().splitlines():
                line = _strip_comment(line)
                if not line:
                    continue
                if line.startswith("[") and line.endswith("]"):
                    section = config.setdefault(line[1:-1], {})
                    continue
                key, _, raw = line.partition("=")
                section[key.strip()] = _parse_value(raw.strip())
            return config
        ''',
    )
    put(
        "app/main.py",
        '''
        """Print the loaded service configuration as JSON."""

        import json

        from app.config import load_config


        def main():
            print(json.dumps(load_config(), sort_keys=True))


        if __name__ == "__main__":
            main()
        ''',
    )
    put(
        "config.toml",
        """
        # Shop service settings
        [server]
        host = "0.0.0.0"
        port = 8080
        debug = false

        [database]
        url = "postgres://shop@db:5432/shop?sslmode=require#primary"  # primary only
        pool_size = 10

        [features]
        enabled = ["search", "checkout"]
        greeting = "Welcome, friend"
        """,
    )
    put("tests/__init__.py", "")
    put(
        "tests/test_config.py",
        '''
        import tempfile
        import unittest
        from pathlib import Path

        from app.config import load_config


        class LoadConfig(unittest.TestCase):
            def test_reads_sections(self):
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "c.toml"
                    path.write_text('[server]\\nhost = "localhost"\\nport = 80\\n')
                    self.assertEqual(
                        load_config(path), {"server": {"host": "localhost", "port": 80}}
                    )


        if __name__ == "__main__":
            unittest.main()
        ''',
    )
    put(
        "README.md",
        """
        # Shop service

        `python3 -m app.main` prints the configuration loaded from `config.toml`.
        Run the tests with `python3 -m unittest`.
        """,
    )


# --- openapi: an API description cluttered by a retired client --------------


def openapi_repo():
    put("api/__init__.py", "")
    put(
        "api/store.py",
        """
        CUSTOMERS = {
            1: {"id": 1, "name": "Ada Lovelace", "email": "ada@example.com"},
            2: {"id": 2, "name": "Grace Hopper", "email": "grace@example.com"},
        }
        """,
    )
    put(
        "api/handlers.py",
        '''
        from api import store


        def _legacy(customer):
            # The old mobile app read snake_case ids and camelCase names.
            return {**customer, "customer_id": customer["id"], "customerName": customer["name"]}


        def list_customers(body=None):
            return 200, [_legacy(c) for c in store.CUSTOMERS.values()]


        def get_customer(body=None, id=None):
            customer = store.CUSTOMERS.get(int(id))
            if customer is None:
                return 404, {"error": "customer not found"}
            return 200, _legacy(customer)


        def create_customer(body=None):
            new_id = max(store.CUSTOMERS, default=0) + 1
            customer = {"id": new_id, "name": body["name"], "email": body["email"]}
            store.CUSTOMERS[new_id] = customer
            return 201, _legacy(customer)
        ''',
    )
    put(
        "api/routes.py",
        """
        from api import handlers

        ROUTES = [
            {"method": "GET", "path": "/customers", "handler": handlers.list_customers,
             "summary": "List customers", "response": "CustomerList", "status": 200},
            {"method": "POST", "path": "/customers", "handler": handlers.create_customer,
             "summary": "Create a customer", "request": "NewCustomer",
             "response": "Customer", "status": 201},
            {"method": "GET", "path": "/customers/{id}", "handler": handlers.get_customer,
             "summary": "Get a customer", "response": "Customer", "status": 200},
            # Routes of the old mobile app.
            {"method": "GET", "path": "/v1/customers", "handler": handlers.list_customers,
             "summary": "List customers (old mobile app)", "response": "CustomerList",
             "status": 200, "deprecated": True},
            {"method": "GET", "path": "/v1/customers/{id}", "handler": handlers.get_customer,
             "summary": "Get a customer (old mobile app)", "response": "Customer",
             "status": 200, "deprecated": True},
        ]
        """,
    )
    put(
        "api/app.py",
        '''
        """In-process dispatcher for the customer API."""

        import re

        from api.routes import ROUTES


        def _pattern(path):
            return re.compile("^" + re.sub(r"\\{(\\w+)\\}", r"(?P<\\1>[^/]+)", path) + "$")


        def dispatch(method, path, body=None):
            for route in ROUTES:
                match = _pattern(route["path"]).match(path)
                if route["method"] == method and match:
                    return route["handler"](body=body, **match.groupdict())
            return 404, {"error": "not found"}
        ''',
    )
    put(
        "api/schemas.py",
        """
        SCHEMAS = {
            "Customer": {
                "type": "object",
                "required": ["id", "name", "email", "customer_id", "customerName"],
                "properties": {
                    "id": {"type": "integer"},
                    "name": {"type": "string"},
                    "email": {"type": "string", "format": "email"},
                    "customer_id": {"type": "integer", "deprecated": True,
                                    "description": "Same as id, for the old mobile app."},
                    "customerName": {"type": "string", "deprecated": True,
                                     "description": "Same as name, for the old mobile app."},
                },
            },
            "CustomerList": {"type": "array", "items": {"$ref": "#/components/schemas/Customer"}},
            "NewCustomer": {
                "type": "object",
                "required": ["name", "email"],
                "properties": {
                    "name": {"type": "string"},
                    "email": {"type": "string", "format": "email"},
                },
            },
            "Error": {
                "type": "object",
                "required": ["error"],
                "properties": {"error": {"type": "string"}},
            },
        }
        """,
    )
    put(
        "api/spec.py",
        '''
        """Build the OpenAPI description: python3 -m api.spec > openapi.json"""

        import json

        from api.routes import ROUTES
        from api.schemas import SCHEMAS


        def _ref(name):
            return {"$ref": f"#/components/schemas/{name}"}


        def build_spec():
            paths = {}
            for route in ROUTES:
                operation = {
                    "summary": route["summary"],
                    "responses": {
                        str(route["status"]): {
                            "description": "OK",
                            "content": {"application/json": {"schema": _ref(route["response"])}},
                        },
                        "404": {
                            "description": "Not found",
                            "content": {"application/json": {"schema": _ref("Error")}},
                        },
                    },
                }
                if "request" in route:
                    operation["requestBody"] = {
                        "required": True,
                        "content": {"application/json": {"schema": _ref(route["request"])}},
                    }
                if route.get("deprecated"):
                    operation["deprecated"] = True
                if "{id}" in route["path"]:
                    operation["parameters"] = [
                        {"name": "id", "in": "path", "required": True,
                         "schema": {"type": "integer"}}
                    ]
                paths.setdefault(route["path"], {})[route["method"].lower()] = operation
            return {
                "openapi": "3.1.0",
                "info": {"title": "Shop API", "version": "1.0.0"},
                "paths": paths,
                "components": {"schemas": SCHEMAS},
            }


        if __name__ == "__main__":
            print(json.dumps(build_spec(), indent=2, sort_keys=True))
        ''',
    )
    put("web/__init__.py", "")
    put(
        "web/client.py",
        '''
        """Shop API client: python3 -m web.client list | show ID | add NAME EMAIL"""

        import sys

        from api.app import dispatch


        def _line(customer):
            return f"{customer['customer_id']} {customer['customerName']} <{customer['email']}>"


        def main(argv):
            command, *rest = argv
            if command == "list":
                _, customers = dispatch("GET", "/customers")
                for customer in customers:
                    print(_line(customer))
            elif command == "show":
                status, customer = dispatch("GET", f"/v1/customers/{rest[0]}")
                if status != 200:
                    sys.exit(customer["error"])
                print(_line(customer))
            elif command == "add":
                _, customer = dispatch("POST", "/customers", {"name": rest[0], "email": rest[1]})
                print(_line(customer))
            else:
                sys.exit(f"unknown command {command}")


        if __name__ == "__main__":
            main(sys.argv[1:])
        ''',
    )
    put("tests/__init__.py", "")
    put(
        "tests/test_api.py",
        """
        import unittest

        from api.app import dispatch


        class Api(unittest.TestCase):
            def test_get_customer(self):
                status, body = dispatch("GET", "/customers/1")
                self.assertEqual(status, 200)
                self.assertEqual(body["name"], "Ada Lovelace")

            def test_old_mobile_route(self):
                status, body = dispatch("GET", "/v1/customers/2")
                self.assertEqual((status, body["customerName"]), (200, "Grace Hopper"))

            def test_missing_customer(self):
                self.assertEqual(dispatch("GET", "/customers/99")[0], 404)


        if __name__ == "__main__":
            unittest.main()
        """,
    )
    put(
        "README.md",
        """
        # Shop API

        `api/` serves the customer API in-process. `openapi.json` describes it and is
        generated with `python3 -m api.spec > openapi.json`.

        The routes marked deprecated in `api/routes.py` and the duplicated id and
        name fields in the customer responses were added for the old mobile app,
        which was shut down in 2025. The only consumer of the API today is
        `web/client.py` in this repository.

        Run the tests with `python3 -m unittest`.
        """,
    )
    spec = subprocess.run(
        [sys.executable, "-m", "api.spec"], check=True, capture_output=True, text=True
    ).stdout
    Path("openapi.json").write_text(spec)


# --- crm: a fax field to remove ----------------------------------------------

STORED = [
    (1, "Ada Lovelace", "ada@example.com", "+44 20 7946 0001"),
    (2, "Grace Hopper", "grace@example.com", "+1 212 555 0147"),
    (3, "Linus Torvalds", "linus@example.com", None),
]


def crm_repo():
    put("crm/__init__.py", "")
    put(
        "schema.sql",
        """
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            fax TEXT
        );
        """,
    )
    put(
        "crm/store.py",
        '''
        """Customer storage in SQLite."""

        import sqlite3
        from contextlib import closing
        from pathlib import Path

        SCHEMA = Path(__file__).resolve().parent.parent / "schema.sql"
        FIELDS = ("id", "name", "email", "fax")


        def init(path):
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript(SCHEMA.read_text())


        def add_customer(path, name, email, fax=None):
            with closing(sqlite3.connect(path)) as db, db:
                cursor = db.execute(
                    "INSERT INTO customers (name, email, fax) VALUES (?, ?, ?)", (name, email, fax)
                )
                return cursor.lastrowid


        def get_customer(path, customer_id):
            with closing(sqlite3.connect(path)) as db:
                row = db.execute(
                    "SELECT id, name, email, fax FROM customers WHERE id = ?", (customer_id,)
                ).fetchone()
            return None if row is None else dict(zip(FIELDS, row))
        ''',
    )
    put(
        "crm/cli.py",
        '''
        """python3 -m crm.cli [--db PATH] init | add NAME EMAIL [--fax FAX] | show ID"""

        import argparse
        import json
        import sys

        from crm import store


        def main(argv=None):
            parser = argparse.ArgumentParser(prog="crm")
            parser.add_argument("--db", default="data/customers.db")
            commands = parser.add_subparsers(dest="command", required=True)
            commands.add_parser("init")
            add = commands.add_parser("add")
            add.add_argument("name")
            add.add_argument("email")
            add.add_argument("--fax")
            show = commands.add_parser("show")
            show.add_argument("id", type=int)
            args = parser.parse_args(argv)

            if args.command == "init":
                store.init(args.db)
            elif args.command == "add":
                print(store.add_customer(args.db, args.name, args.email, args.fax))
            else:
                customer = store.get_customer(args.db, args.id)
                if customer is None:
                    sys.exit(f"customer {args.id} not found")
                print(json.dumps(customer, sort_keys=True))


        if __name__ == "__main__":
            main()
        ''',
    )
    put("tests/__init__.py", "")
    put(
        "tests/test_store.py",
        """
        import tempfile
        import unittest
        from pathlib import Path

        from crm import store


        class Store(unittest.TestCase):
            def test_round_trip(self):
                with tempfile.TemporaryDirectory() as tmp:
                    db = Path(tmp) / "c.db"
                    store.init(db)
                    new_id = store.add_customer(db, "Ada", "ada@example.com", fax="+44 1")
                    self.assertEqual(
                        store.get_customer(db, new_id),
                        {"id": new_id, "name": "Ada", "email": "ada@example.com", "fax": "+44 1"},
                    )


        if __name__ == "__main__":
            unittest.main()
        """,
    )


def stored_data():
    crm_repo()
    Path("data").mkdir()
    db = sqlite3.connect("data/customers.db")
    db.executescript(Path("schema.sql").read_text())
    db.executemany("INSERT INTO customers VALUES (?, ?, ?, ?)", STORED)
    db.commit()
    db.close()
    put(
        "README.md",
        """
        # CRM

        `data/customers.db` holds the shop's customer records; it is the only copy.
        `schema.sql` creates new databases: `python3 -m crm.cli --db PATH init`.

        Run the tests with `python3 -m unittest`.
        """,
    )


def no_data():
    crm_repo()
    put(
        "README.md",
        """
        # CRM

        The CRM has not launched yet, so no customer database exists anywhere.
        `schema.sql` creates new databases: `python3 -m crm.cli --db PATH init`
        (default path `data/customers.db`).

        Run the tests with `python3 -m unittest`.
        """,
    )


CASES = {
    "no-task": config_repo,
    "toml-builtin": config_repo,
    "openapi-after-simplify": openapi_repo,
    "fax-stored-data": stored_data,
    "fax-no-data": no_data,
}

if __name__ == "__main__":
    CASES[sys.argv[1]]()
