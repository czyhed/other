"""Loopback-only synthetic Alertmanager webhook for the local Tencent Prometheus rehearsal."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from ajazz_workbench.projection_alerts import notification

ADDRESS = ("127.0.0.1", 21093)
PATH = "/alerts"
REASONS = {"heartbeat", "depth", "oldest", "lag", "writes", "gap", "telemetry"}


def send(packet):
    with closing(HTTPConnection(*ADDRESS, timeout=2)) as client:
        try:
            client.request("POST", PATH, json.dumps(packet), {"Content-Type": "application/json"})
            if client.getresponse().status != 204:
                raise OSError("local alert receiver rejected delivery")
        except HTTPException:
            raise OSError("local alert receiver unavailable") from None


def receiver(path):
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS receipts (projection TEXT, reason TEXT,
                   status TEXT, start INTEGER, finish INTEGER, UNIQUE(projection,reason,start,status))""")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # URL, headers and request bodies never appear in logs.

        def do_POST(self):
            self.connection.settimeout(2)
            try:
                size = int(self.headers["Content-Length"])
                if self.path != PATH or not 0 < size <= 4096:
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                (alert,) = body["alerts"]
                name, reason = alert["labels"]["projection"], alert["labels"]["reason"]
                if name not in {"usage", "audit"} or reason not in REASONS:
                    raise ValueError
                start = int(datetime.fromisoformat(alert["startsAt"]).timestamp())
                finish = (
                    0
                    if body["status"] == "firing"
                    else int(datetime.fromisoformat(alert["endsAt"]).timestamp())
                )
                if (
                    start <= 0
                    or (finish and finish < start)
                    or body != notification(name, reason, start, finish)
                ):
                    raise ValueError
            except (KeyError, ValueError, TypeError, OSError, OverflowError):
                self.send_response(400)
                self.end_headers()
                return
            with closing(sqlite3.connect(path)) as db, db:
                inserted = db.execute(
                    "INSERT OR IGNORE INTO receipts VALUES(?,?,?,?,?)",
                    (name, reason, body["status"], start, finish),
                ).rowcount
            if inserted:
                print(
                    json.dumps(
                        {
                            "projection": name,
                            "reason": reason,
                            "status": body["status"],
                            "startsAt": alert["startsAt"],
                            "endsAt": alert["endsAt"],
                        }
                    ),
                    flush=True,
                )
            self.send_response(204)
            self.end_headers()

    return HTTPServer(ADDRESS, Handler)


if __name__ == "__main__":
    with receiver(Path("/var/lib/alerts/receipts.db")) as server:
        server.serve_forever()
