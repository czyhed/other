"""Disposable local workload used to verify a staged release and process restart."""

import os
import signal
import sys
from pathlib import Path
from uuid import uuid4


def restart(*_):
    os.execv(sys.executable, [sys.executable, "-I", "/rehearsal/release.py"])


if __name__ == "__main__":
    signal.signal(signal.SIGHUP, restart)
    boot = Path("/rehearsal/boot")
    ready = boot.with_suffix(".new")
    ready.write_text(str(uuid4()))
    ready.replace(boot)
    while True:
        signal.pause()
