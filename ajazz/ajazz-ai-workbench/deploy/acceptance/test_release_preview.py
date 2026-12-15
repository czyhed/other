"""Publish gate: a healthy API cannot hide a missing projection."""

import json
import os
import subprocess
import sys
import unittest
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import BaseHandler, ProxyHandler, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from release_preview import check_admin_assets, check_inventory


class AdminAssets(unittest.TestCase):
    def test_each_referenced_asset_must_match_the_build_after_early_closes(self):
        js, css = "/admin/assets/app.js", "/admin/assets/site.css"
        built = {js: b"application", css: b"stylesheet"}
        manifest = {path: [len(data), sha256(data).hexdigest()] for path, data in built.items()}
        served = built.copy()
        responses = {path: [] for path in built}

        class ObserveAssets(BaseHandler):
            def http_response(self, request, response):
                if request.selector in responses:
                    responses[request.selector].append(response)
                return response

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/admin/":
                    body = f'''<script src="{js}"></script><link href = '{css}'>'''.encode()
                else:
                    body = served[self.path]
                self.send_response(200)
                # Even a truncated response has consistent framing and a valid first byte.
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            self.addCleanup(thread.join)
            try:
                client = build_opener(ProxyHandler({}))
                origin = f"http://127.0.0.1:{server.server_port}"
                for invalid in (b"s", b"x" * len(built[css])):
                    with self.subTest(invalid=invalid):
                        served[css] = invalid
                        with self.assertRaisesRegex(ValueError, "asset.*build"):
                            check_admin_assets(client, origin, manifest)
                served[css] = built[css]
                client = build_opener(ProxyHandler({}), ObserveAssets())
                self.assertEqual(check_admin_assets(client, origin, manifest), [js, css])
                for path, body in built.items():
                    # HTTPResponse.length counts the Content-Length bytes still unread at close.
                    observed = [(r.closed, len(body) - r.length) for r in responses[path]]
                    self.assertEqual(observed, [(True, 1)] * 8 + [(True, len(body))], path)
            finally:
                server.shutdown()


class PublishGate(unittest.TestCase):
    def test_missing_usage_worker_blocks_release(self):
        with self.assertRaisesRegex(ValueError, "usage-projection"):
            check_inventory({"api": {}}, 21113)

    def setUp(self):
        # `config` is client-side only and prints into memory (no environment files/engine).
        deploy = Path(__file__).resolve().parents[1]
        self.services = json.loads(
            subprocess.check_output(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    "/dev/null",
                    "-p",
                    "ajazz-audit11-smoke",
                    "-f",
                    str(deploy / "compose.release-local.yaml"),
                    "config",
                    "--format",
                    "json",
                ],
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": os.environ["HOME"],
                    "RELEASE_PORT": "21113",
                    "RELEASE_STATE": "/tmp/unused",
                    "RELEASE_VERIFIER": "unused",
                    "RELEASE_PRICES": "[]",
                    "RELEASE_IMAGE": "unused:local",
                    "RELEASE_OWNER": "unused",
                },
            )
        )["services"]

    def test_checked_in_compose_is_complete(self):
        check_inventory(self.services, 21113)

    def test_published_database_is_rejected(self):
        self.services["postgres"]["ports"] = [{"published": "5432"}]
        with self.assertRaisesRegex(ValueError, "postgres"):
            check_inventory(self.services, 21113)

    def test_public_api_is_rejected(self):
        self.services["edge"]["ports"][0]["host_ip"] = "0.0.0.0"
        with self.assertRaisesRegex(ValueError, "loopback"):
            check_inventory(self.services, 21113)

    def test_no_supervision_blocks_release(self):
        self.services["audit-projection"]["restart"] = "no"
        with self.assertRaisesRegex(ValueError, "audit-projection"):
            check_inventory(self.services, 21113)

    def test_missing_receiver_check_blocks_release(self):
        del self.services["alert-receiver"]["healthcheck"]
        with self.assertRaisesRegex(ValueError, "alert-receiver"):
            check_inventory(self.services, 21113)
