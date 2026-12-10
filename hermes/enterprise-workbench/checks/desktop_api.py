"""Offline desktop/server wire contract; no credentials, external calls or persistent profile."""
import json
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'server'), str(ROOT / 'server/tests')]
from test_backend import LocalSQLite
from workbench.api import create_app
from workbench.config import Settings
from workbench.dingtalk import DingTalk, TOKEN, CONTACT
from workbench.store import Store


def fixture(request):
    if request.method == 'POST' and str(request.url) == TOKEN:
        assert json.loads(request.content)['code'] == 'only-this-local-check'
        return httpx.Response(200, json={'corpId':'fixture-corp','accessToken':'test-only'})
    assert request.method == 'GET' and str(request.url) == CONTACT
    return httpx.Response(200, json={'unionId':'test-member'})


def main():
    with TemporaryDirectory() as temp, socket.socket() as sock, httpx.Client(transport=httpx.MockTransport(fixture)) as upstream:
        dir_ = Path(temp)
        settings = Settings('https://example.invalid', 'test-app', 'unused-fixture', 'fixture-corp')
        store = Store(LocalSQLite(dir_ / 'db.sqlite'))
        store.check_realm(settings, initialize=True)
        wid = store.enroll('test-member', 'Offline employee')
        store.assign(wid, 'brief', '---\nname: brief\ndescription: Short brief\n---\nList outcomes first.\n')
        # Record only what the native launcher normally receives; this test doesn't start a model/desktop.
        child = dir_ / 'capture'
        child.write_text('#!/bin/sh\numask 077\n/bin/cat > "$(dirname "$0")/received.json"\n')
        child.chmod(0o700)
        sock.bind(('127.0.0.1', 0)); sock.listen()
        server = uvicorn.Server(uvicorn.Config(create_app(store, DingTalk(settings, upstream)), access_log=False, log_level='error'))
        thread = Thread(target=server.run, kwargs={'sockets':[sock]}); thread.start()
        try:
            subprocess.run(['node', str(ROOT / 'checks/desktop-api.cjs'), f'http://127.0.0.1:{sock.getsockname()[1]}', temp, wid], timeout=30, check=True)
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == '__main__':
    main()
