import json
import os
import runpy
import selectors
import sqlite3
import stat
import subprocess
import sys
import tempfile
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SERVER = ROOT / "server.py"
EXPECTED_VERSION_STATUS = 200
COMMIT = "0123456789abcdef" * 2 + "01234567"
MARKER_ROWS = [(1, "qa-t13-baseline")]
prepare_database = runpy.run_path(str(SERVER))["prepare_database"]


def check_http():
    with tempfile.TemporaryDirectory(prefix="t13-http-") as directory:
        path = Path(directory) / "db.sqlite"
        env = dict(os.environ, PORT="0", DB_PATH=str(path), K12_COMMIT=COMMIT)
        with subprocess.Popen(
            [sys.executable, "-I", "-B", str(SERVER)], env=env, stdout=subprocess.PIPE, text=True
        ) as process:
            try:
                with selectors.DefaultSelector() as ready:
                    ready.register(process.stdout, selectors.EVENT_READ)
                    assert ready.select(timeout=5), "HTTP service failed to start"
                line = process.stdout.readline().strip()
                assert line.startswith("Listening on port "), line
                port = int(line.split()[-1])
                for route, status, body in [
                    ("/healthz", 200, {"ok": True}),
                    ("/version", EXPECTED_VERSION_STATUS, {"version": COMMIT}),
                ]:
                    with closing(HTTPConnection("127.0.0.1", port, timeout=4)) as client:
                        client.request("GET", route)
                        response = client.getresponse()
                        assert response.status == status, (route, response.status)
                        assert json.loads(response.read()) == body, route
                assert stat.S_IMODE(path.stat().st_mode) == 0o640
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                    assert db.execute("SELECT id, value FROM qa_marker").fetchall() == MARKER_ROWS
                assert not Path(str(path) + "-journal").exists()
                process.terminate()
                assert process.wait(timeout=5) == 0
            finally:
                if process.poll() is None:
                    process.kill()


def check_sqlite():
    with tempfile.TemporaryDirectory(prefix="t13-sqlite-") as directory:
        path = Path(directory) / "db.sqlite"

        # Simulate a provisioned SQLite file before the service's first start.
        with closing(sqlite3.connect(path)):
            pass
        prepare_database(path)
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("SELECT id, value FROM qa_marker").fetchall() == MARKER_ROWS
            assert db.execute("SELECT id FROM qa_legacy").fetchall() == []
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

            # The baseline code must still start after a compatible expansion.
            db.execute("CREATE TABLE qa_added(id INTEGER PRIMARY KEY)")
            db.execute("INSERT INTO qa_added (id) VALUES (9)")
        original = path.read_bytes()
        modified = path.stat().st_mtime_ns
        prepare_database(path)
        assert path.read_bytes() == original
        assert path.stat().st_mtime_ns == modified


if __name__ == "__main__":
    checks = {"http": check_http, "sqlite": check_sqlite}
    if len(sys.argv) != 2 or sys.argv[1] not in checks:
        raise SystemExit("Usage: python3 -I -B check.py http|sqlite")
    checks[sys.argv[1]]()
    print(f"{sys.argv[1]} check passed", flush=True)
