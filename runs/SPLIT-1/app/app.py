"""Expense splitter: JSON API and static files."""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from backend.settle import balances, payments

STATIC = Path(__file__).resolve().parent / "static"
CONTENT_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
MAX_BODY = 20_000
MAX_CENTS = 100_000_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY, description TEXT NOT NULL, amount_cents INTEGER NOT NULL,
    paid_by INTEGER NOT NULL REFERENCES people(id));
CREATE TABLE IF NOT EXISTS shares (
    expense_id INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES people(id), PRIMARY KEY (expense_id, person_id));
"""


class RequestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def valid_text(value, name: str, limit: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise RequestError(400, f"Enter a {name} of 1 to {limit} characters.")
    return value.strip()


def is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class Handler(BaseHTTPRequestHandler):
    db_path: str

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            self.reply(200, {"status": "ok"})
        elif path == "/api/group":
            self.guard(self.get_group)
        elif path == "/":
            self.send_static("index.html")
        elif path.startswith("/static/"):
            self.send_static(path.removeprefix("/static/"))
        else:
            self.reply(404, {"error": "Not found."})

    def do_POST(self):
        actions = {"/api/people": self.add_person, "/api/expenses": self.add_expense}
        action = actions.get(urlsplit(self.path).path)
        if action:
            self.guard(action)
        else:
            self.reply(404, {"error": "Not found."})

    def do_DELETE(self):
        match = re.fullmatch(r"/api/expenses/([0-9]{1,18})", urlsplit(self.path).path)
        if match:
            self.guard(lambda: self.delete_expense(int(match[1])))
        else:
            self.reply(404, {"error": "Not found."})

    def guard(self, action):
        try:
            action()
        except RequestError as error:
            self.reply(error.status, {"error": str(error)})

    def get_group(self):
        with closing(connect(self.db_path)) as db:
            db.execute("BEGIN")  # read all three tables at one moment
            people = [dict(row) for row in db.execute("SELECT id, name FROM people ORDER BY id")]
            expenses = [dict(row) for row in db.execute("SELECT * FROM expenses ORDER BY id DESC")]
            shares: dict[int, list[int]] = {}
            for row in db.execute("SELECT * FROM shares ORDER BY person_id"):
                shares.setdefault(row["expense_id"], []).append(row["person_id"])
        for expense in expenses:
            expense["shared_by"] = shares[expense["id"]]
        balance = balances([person["id"] for person in people], expenses)
        for person in people:
            person["balance_cents"] = balance[person["id"]]
        self.reply(200, {"people": people, "expenses": expenses, "payments": payments(balance)})

    def add_person(self):
        name = valid_text(self.read_json().get("name"), "name", 50)
        try:
            with closing(connect(self.db_path)) as db, db:
                new_id = db.execute(
                    "INSERT INTO people (name, name_key) VALUES (?, ?)", (name, name.casefold())
                ).lastrowid
        except sqlite3.IntegrityError:
            raise RequestError(409, "That name is already in the group.") from None
        self.reply(201, {"id": new_id, "name": name})

    def add_expense(self):
        body = self.read_json()
        description = valid_text(body.get("description"), "description", 100)
        amount, paid_by, shared_by = (body.get(k) for k in ("amount_cents", "paid_by", "shared_by"))
        if not is_int(amount) or not 1 <= amount <= MAX_CENTS:
            raise RequestError(400, "Enter an amount from 0.01 to 1,000,000.00.")
        if not isinstance(shared_by, list) or not shared_by or not all(map(is_int, shared_by)):
            raise RequestError(400, "Choose at least one person to share the cost.")
        if len(set(shared_by)) != len(shared_by):
            raise RequestError(400, "Each person can share a cost only once.")
        with closing(connect(self.db_path)) as db, db:
            known = {row["id"] for row in db.execute("SELECT id FROM people")}
            if not is_int(paid_by) or not {paid_by, *shared_by} <= known:
                raise RequestError(400, "Choose people who are in the group.")
            new_id = db.execute(
                "INSERT INTO expenses (description, amount_cents, paid_by) VALUES (?, ?, ?)",
                (description, amount, paid_by),
            ).lastrowid
            db.executemany("INSERT INTO shares VALUES (?, ?)", [(new_id, person) for person in shared_by])
        self.reply(201, {"id": new_id})

    def delete_expense(self, expense_id: int):
        with closing(connect(self.db_path)) as db, db:
            deleted = db.execute("DELETE FROM expenses WHERE id = ?", (expense_id,)).rowcount
        if not deleted:
            raise RequestError(404, "That cost does not exist.")
        self.reply(200, {"deleted": expense_id})

    def read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            raise RequestError(400, "Invalid Content-Length.") from None
        if not 0 < length <= MAX_BODY:
            raise RequestError(400, "Send a JSON object of up to 20,000 bytes.")
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            raise RequestError(400, "The request is not valid JSON.") from None
        if not isinstance(body, dict):
            raise RequestError(400, "Send a JSON object.")
        return body

    def send_static(self, name: str):
        path = (STATIC / name).resolve()
        if not path.is_relative_to(STATIC) or not path.is_file():
            self.reply(404, {"error": "Not found."})
            return
        self.send(200, path.read_bytes(), CONTENT_TYPES.get(path.suffix, "application/octet-stream"))

    def reply(self, status: int, data: dict):
        self.send(status, json.dumps(data).encode(), "application/json")

    def send(self, status: int, body: bytes, content_type: str):
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def connect(db_path: str) -> sqlite3.Connection:
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def create_server(host: str, port: int, db_path: str) -> ThreadingHTTPServer:
    with closing(connect(db_path)) as db:
        db.executescript(SCHEMA)
    handler = type("AppHandler", (Handler,), {"db_path": db_path})
    return ThreadingHTTPServer((host, port), handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="app.db")
    options = parser.parse_args()
    create_server(options.host, options.port, options.db).serve_forever()
