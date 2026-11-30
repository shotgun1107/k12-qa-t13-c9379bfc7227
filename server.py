import json
import os
import signal
import sqlite3
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MARKER = "qa-t13-baseline"
VERSION_STATUS = HTTPStatus.SERVICE_UNAVAILABLE


def marker_table_exists(db):
    return db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'qa_marker'"
    ).fetchone() is not None


def verify_marker(db):
    if db.execute("SELECT value FROM qa_marker WHERE id = 1").fetchone() != (MARKER,):
        raise RuntimeError("Invalid T13 baseline marker")


def prepare_database(path):
    if path.exists():
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as reader:
            if marker_table_exists(reader):
                verify_marker(reader)
                return

    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not marker_table_exists(db):
            db.execute("CREATE TABLE qa_marker(id INTEGER PRIMARY KEY, value TEXT)")
            db.execute("INSERT INTO qa_marker (id, value) VALUES (1, ?)", (MARKER,))
            db.execute("CREATE TABLE qa_legacy(id INTEGER PRIMARY KEY)")
        verify_marker(db)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            status, result = HTTPStatus.OK, {"ok": True}
        elif self.path == "/version":
            status, result = VERSION_STATUS, {"version": self.server.commit}
        else:
            status, result = HTTPStatus.NOT_FOUND, {"error": "not found"}

        body = json.dumps(result).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    os.umask(0o027)
    prepare_database(Path(os.environ.get("DB_PATH", "/data/db.sqlite")))

    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    port = int(os.environ.get("PORT", "8080"))
    with ThreadingHTTPServer(("0.0.0.0", port), Handler) as server:
        server.commit = os.environ.get("K12_COMMIT", "local")
        server.timeout = 0.25
        print(f"Listening on port {server.server_port}", flush=True)
        while not stopping:
            server.handle_request()


if __name__ == "__main__":
    main()
