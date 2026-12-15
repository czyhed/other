import json
import os
import sqlite3
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import pytest
from ajazz_workbench import projection_alerts as monitor
from ajazz_workbench import projection_receiver as webhook
from ajazz_workbench.audit import stream
from ajazz_workbench.services.usage_events import _usage_keys
from redis import Redis


@pytest.fixture
def queues():
    url = os.getenv("AUTH_TEST_REDIS_URL")
    if not url:
        pytest.skip("requires isolated Redis 7.2+")
    enterprise = uuid4().hex
    with Redis.from_url(url) as redis:
        try:
            yield redis, enterprise
        finally:
            redis.delete(_usage_keys(enterprise)[0], stream(enterprise))


def test_live_queue_distinguishes_unread_from_pending_and_idle_from_stopped(
    queues, tmp_path, monkeypatch
):
    redis, enterprise = queues
    heartbeat = tmp_path / "heartbeat"
    heartbeat.touch()
    os.utime(heartbeat, (100, 100))
    monkeypatch.setattr(monitor, "time", SimpleNamespace(time=lambda: 107))
    oldest = redis.time()[0] - 90
    for key, group in [
        (_usage_keys(enterprise)[0], "projection"),
        (stream(enterprise), "platform-audit-v1"),
    ]:
        redis.xgroup_create(key, group, id="0", mkstream=True)
        redis.xadd(key, {"event": "sensitive-marker"}, id=f"{oldest * 1000}-0")
        redis.xadd(key, {"event": "sensitive-marker"})
        redis.xreadgroup(group, "worker", {key: ">"}, count=1)

    def audit_idle_seconds():
        (consumer,) = redis.xinfo_consumers(stream(enterprise), "platform-audit-v1")
        return consumer["idle"] // 1000

    before = redis.time()[0]
    idle_before = audit_idle_seconds()
    readings = monitor.sample(redis, enterprise, tmp_path)
    idle_after = audit_idle_seconds()
    after = redis.time()[0]
    assert set(readings) == {"audit", "usage"}
    for metrics in readings.values():
        assert (metrics["depth"], metrics["pending"], metrics["lag"]) == (2, 1, 1)
        assert before - oldest <= metrics["oldest_seconds"] <= after - oldest
    assert readings["usage"]["heartbeat_seconds"] == 7
    assert idle_before <= readings["audit"]["heartbeat_seconds"] <= idle_after
    assert "sensitive-marker" not in str(readings)


def test_restarts_retry_identical_transition_then_send_recovery(tmp_path):
    state = tmp_path / "alerts.db"
    transitions = []
    settings = monitor.Limits(depth=2)
    metrics = {
        "depth": 2,
        "pending": 0,
        "lag": 0,
        "oldest_seconds": 0,
        "heartbeat_seconds": 0,
        "dead_letters": 0,
        "coverage_gap": 0,
        "gap_at": 0,
        "repeated_db_error_at": 0,
    }

    def send(body):
        transitions.append(body)
        if len(transitions) == 1:
            raise OSError("receiver lost acknowledgement")

    def poll(now):
        with monitor.Alerts(state, settings) as alerts:
            alerts.poll({"usage": metrics, "audit": dict(metrics, depth=0)}, now, send)

    poll(100)
    poll(105)
    poll(110)
    poll(115)
    metrics["depth"] = 0
    poll(120)
    poll(125)
    poll(130)
    assert [body["status"] for body in transitions] == ["firing", "firing", "resolved"]
    assert transitions[0] == transitions[1]
    fired, recovered = transitions[0]["alerts"][0], transitions[-1]["alerts"][0]
    assert fired["labels"] == {
        "alertname": "ProjectionHealth",
        "projection": "usage",
        "reason": "depth",
    }
    assert fired["startsAt"] == recovered["startsAt"]
    assert fired["fingerprint"] == recovered["fingerprint"]
    assert recovered["endsAt"] > recovered["startsAt"]


def test_conditions_hold_during_blindness_and_recover_without_deleting_dead_letters(tmp_path):
    emitted = []
    metrics = {
        "depth": 1,
        "pending": 0,
        "lag": 15,
        "oldest_seconds": 130,
        "heartbeat_seconds": -1,
        "dead_letters": 1,
        "coverage_gap": 1,
        "gap_at": 0,
        "repeated_db_error_at": 100,
    }
    with monitor.Alerts(tmp_path / "state", monitor.Limits(lag=10)) as alerts:

        def poll(now, reading):
            alerts.poll(
                {"audit": reading},
                now,
                lambda body: emitted.append((body["status"], body["commonLabels"]["reason"])),
            )

        poll(101, metrics)
        poll(106, metrics)
        reasons = {"heartbeat", "oldest", "lag", "writes", "gap"}
        assert set(emitted) == {("firing", reason) for reason in reasons}
        poll(200, None)
        poll(205, None)
        assert emitted[-1] == ("firing", "telemetry")
        assert all(s == "firing" for s, _ in emitted)
        metrics.update(lag=0, oldest_seconds=0, heartbeat_seconds=0)
        poll(210, metrics)
        poll(215, metrics)
        assert {r for s, r in emitted if s == "resolved"} == reasons | {"telemetry"}
        assert len(emitted) == 12


async def test_capture_failure_from_actual_audit_enqueue_is_only_a_numeric_gap(
    queues, tmp_path, monkeypatch
):
    from ajazz_workbench.audit import observe
    from ajazz_workbench.projection_signals import instrument
    from redis.asyncio import Redis as AsyncRedis

    redis, enterprise = queues
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    redis.set(stream(enterprise), "private-marker")
    with instrument("api", tmp_path, 60):
        async with AsyncRedis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as writer:
            await observe(writer, None, enterprise, "login_failed")
    assert (tmp_path / "audit.gap").is_file()
    assert (tmp_path / "audit.gap").read_bytes() == b""


async def test_only_repeated_database_failures_mark_projection_write_alarm(tmp_path):
    from ajazz_workbench.projection_signals import instrument
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.ext.asyncio import create_async_engine

    url = os.getenv("ROSTER_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires isolated PostgreSQL")
    engine = create_async_engine(url)
    try:
        with instrument("usage", tmp_path, 90):
            for count in (1, 2):
                with pytest.raises(DBAPIError):
                    async with engine.begin() as db:
                        await db.execute(text("INSERT INTO missing_projection_fixture VALUES (1)"))
                assert (tmp_path / "usage.repeated").exists() == (count == 2)
    finally:
        await engine.dispose()


# Hand-authored examples of the local Alertmanager generic webhook v4 profile.
# Keep these independent of notification(), including its labels and zero end time.
WEBHOOK_FIXTURES = Path(__file__).parent / "fixtures" / "alertmanager-v4"


def test_serialized_sender_matches_alertmanager_v4_fixtures(monkeypatch):
    requests = []

    class Capture(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.path, self.headers.get_content_type(), body))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Capture) as server:
        monkeypatch.setattr(webhook, "ADDRESS", server.server_address)
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            for end in (0, 130):
                webhook.send(monitor.notification("audit", "writes", 100, end))
        finally:
            server.shutdown()
            thread.join()
    for (path, media_type, body), status in zip(requests, ("firing", "resolved"), strict=True):
        assert (path, media_type) == ("/alerts", "application/json")
        expected = json.loads((WEBHOOK_FIXTURES / f"{status}.json").read_bytes())
        assert json.dumps(json.loads(body), sort_keys=True) == json.dumps(expected, sort_keys=True)


def test_loopback_receiver_accepts_alertmanager_retry_once_and_rejects_extra_content(
    tmp_path, monkeypatch
):
    firing = (WEBHOOK_FIXTURES / "firing.json").read_bytes()
    resolved = (WEBHOOK_FIXTURES / "resolved.json").read_bytes()
    path = tmp_path / "receipts"
    monkeypatch.setattr(webhook, "ADDRESS", ("127.0.0.1", 0))
    with webhook.receiver(path) as server:

        def post(body):
            with closing(HTTPConnection(*server.server_address, timeout=2)) as client:
                client.request("POST", "/alerts", body, {"Content-Type": "application/json"})
                return client.getresponse().status

        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            assert [post(body) for body in (firing, firing, resolved)] == [204, 204, 204]
            monkeypatch.setattr(webhook, "ADDRESS", server.server_address)
            with pytest.raises(OSError, match="rejected delivery"):
                webhook.send(json.loads(firing) | {"private-marker": "secret"})
        finally:
            server.shutdown()
            thread.join()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT projection,reason,status,start,finish FROM receipts ORDER BY rowid"
        ).fetchall() == [
            ("audit", "writes", "firing", 100, 0),
            ("audit", "writes", "resolved", 100, 130),
        ]


def test_tencent_prometheus_textfile_exposes_confirmed_alert_and_fresh_sample(queues, tmp_path):
    redis, enterprise = queues
    with monitor.Alerts(tmp_path / "state", monitor.Limits()) as alerts:
        metrics = monitor.sample(redis, enterprise, tmp_path)
        for now in [100, 105]:
            alerts.poll(metrics, now, lambda _: None)
        path = tmp_path / "projection.prom"
        alerts.export(path, metrics, now)
        output = path.read_text()
        assert 'ajazz_projection_alarm{projection="usage",reason="heartbeat"} 1\n' in output
        assert 'ajazz_projection_pending{projection="audit"} 0\n' in output
        assert "ajazz_projection_sample_timestamp_seconds 105\n" in output
        assert enterprise not in output
