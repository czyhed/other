"""Opt-in observation on the existing process entry points. Marker files contain no payload."""

import logging
import os
import runpy
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, event


def _mark(path):
    try:
        path.touch()
    except OSError:
        # Monitoring storage must not change the caller's business outcome.
        pass


@contextmanager
def instrument(role, directory, window):
    previous_factory = logging.getLogRecordFactory()

    def write_failed():
        last = directory / (role + ".write_error")
        try:
            if 0 <= time.time() - last.stat().st_mtime <= window:
                _mark(directory / (role + ".repeated"))
        except OSError:
            pass
        _mark(last)

    def capture(*args, **kwargs):
        record = previous_factory(*args, **kwargs)
        if role == "audit" and record.msg == "platform_audit_outbox_write_failed":
            write_failed()
        elif role == "api" and record.msg == "platform_audit_gap action=%s":
            _mark(directory / "audit.gap")
        elif (
            role == "api"
            and isinstance(record.msg, str)
            and record.msg.split(" ", 1)[0] == "usage_event_write_failed"
        ):
            _mark(directory / "usage.gap")
        return record

    def db_error(context):
        statement = context.statement
        if statement and statement.lstrip().split(None, 1)[0].upper() not in {
            "INSERT",
            "DELETE",
            "UPDATE",
            "COMMIT",
        }:
            return
        write_failed()

    if role in {"api", "audit"}:
        logging.setLogRecordFactory(capture)
    if role != "api":
        event.listen(Engine, "handle_error", db_error)
    try:
        yield
    finally:
        if role in {"api", "audit"}:
            logging.setLogRecordFactory(previous_factory)
        if role != "api":
            event.remove(Engine, "handle_error", db_error)


if __name__ == "__main__":
    role = sys.argv.pop(1)
    module = {
        "usage": "ajazz_workbench.usage_projection",
        "audit": "ajazz_workbench.audit_projection",
        "api": "uvicorn",
    }[role]
    with instrument(role, Path("/run/projection"), int(os.getenv("ALERT_WINDOW_SECONDS", "90"))):
        runpy.run_module(module, run_name="__main__", alter_sys=True)
