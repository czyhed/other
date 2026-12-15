"""Passive readiness checks; never consume a stream or send a notification."""

import os
import sys
import time
from pathlib import Path

from ajazz_workbench.audit_projection import readiness_key
from redis import Redis

if sys.argv[1] == "api":
    import http.client
    import socket
    import ssl

    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect("/run/web/api.sock")
        with ssl.create_default_context(cafile="/tls/cert.pem").wrap_socket(
            sock, server_hostname="127.0.0.1"
        ) as conn:
            conn.sendall(b"GET /api/v1/health/ready HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
            response = http.client.HTTPResponse(conn)
            response.begin()
            sys.exit(response.status != 200)

if sys.argv[1] == "audit":
    with Redis.from_url(os.environ["REDIS_URL"]) as redis:
        sys.exit(not redis.exists(readiness_key(os.environ["DINGTALK_CORP_ID"])))

metrics = Path("/var/lib/alerts/projection.prom")
text = metrics.read_text()
sys.exit(
    not (
        0 <= time.time() - metrics.stat().st_mtime < 15
        and all(
            f'ajazz_projection_depth{{projection="{name}"}}' in text for name in ("audit", "usage")
        )
    )
)
