"""Read projection telemetry without transferring stream fields or updating consumer state."""

import fcntl
import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from redis import Redis
from redis.exceptions import RedisError

from ajazz_workbench.audit import stream
from ajazz_workbench.audit_projection import GROUP
from ajazz_workbench.services.usage_events import _usage_keys
from ajazz_workbench.usage_projection import _GROUP

# Only numeric metadata crosses Redis's boundary. Both workers delete committed entries.
_QUEUE = """
local function fields(pairs)
  local out = {}
  for i=1,#pairs,2 do out[pairs[i]] = pairs[i+1] end
  return out
end
local depth = redis.call('XLEN', KEYS[1])
local age, pending, lag, idle = 0, 0, depth, -1
if depth > 0 then
  local first = redis.call('XRANGE', KEYS[1], '-', '+', 'COUNT', 1)[1][1]
  local clock = redis.call('TIME')
  age = math.max(0, clock[1] - math.floor(tonumber(string.match(first, '^%d+'))/1000))
end
if redis.call('EXISTS', KEYS[1]) == 1 then
  for _, row in ipairs(redis.call('XINFO', 'GROUPS', KEYS[1])) do
    local g = fields(row)
    if g.name == ARGV[1] then
      pending, lag = g.pending, g.lag or -1
      if ARGV[2] == 'audit' then
        for _, c in ipairs(redis.call('XINFO', 'CONSUMERS', KEYS[1], ARGV[1])) do
          local seconds = math.floor(fields(c).idle/1000)
          if idle < 0 or seconds < idle then idle = seconds end
        end
      end
    end
  end
end
return {depth, age, pending, lag, idle}
"""


def _mtime(path):
    try:
        return int(path.stat().st_mtime)
    except FileNotFoundError:
        return 0


def sample(redis, enterprise: str, directory: Path):
    usage, coverage = _usage_keys(enterprise)
    readings = {}
    for name, key, group in [("usage", usage, _GROUP), ("audit", stream(enterprise), GROUP)]:
        try:
            with redis.pipeline(transaction=True) as pipe:
                pipe.eval(_QUEUE, 1, key, group, name)
                if name == "usage":
                    pipe.hlen(key + ":dead-letter").hexists(coverage, "gap")
                else:
                    pipe.xlen(key + ":dead")
                (depth, age, pending, lag, heartbeat), dead, *gap = pipe.execute()
            if name == "usage":
                stamp = _mtime(directory / "heartbeat")
                heartbeat = max(0, int(time.time() - stamp)) if stamp else -1
            readings[name] = {
                "depth": depth,
                "oldest_seconds": age,
                "pending": pending,
                "lag": lag,
                "heartbeat_seconds": heartbeat,
                "dead_letters": dead,
                "coverage_gap": int(any(gap)),
                "gap_at": _mtime(directory / (name + ".gap")),
                "repeated_db_error_at": _mtime(directory / (name + ".repeated")),
            }
        except (RedisError, OSError):
            readings[name] = None
    return readings


@dataclass(frozen=True)
class Limits:
    depth: int = 100
    lag: int = 100
    oldest_seconds: int = 120
    heartbeat_seconds: int = 20
    window: int = 90


def _timestamp(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat().replace("+00:00", "Z")


def notification(projection, reason, start, end):
    # Alertmanager v4 generic webhook used with Tencent Managed Service for Prometheus.
    labels = {"alertname": "ProjectionHealth", "projection": projection, "reason": reason}
    status = "resolved" if end else "firing"
    fingerprint = hashlib.sha256(f"{projection}/{reason}".encode()).hexdigest()[:16]
    item = {
        "status": status,
        "labels": labels,
        "annotations": {},
        "startsAt": _timestamp(start),
        "endsAt": _timestamp(end) if end else "0001-01-01T00:00:00Z",
        "generatorURL": "",
        "fingerprint": fingerprint,
    }
    return {
        "version": "4",
        "receiver": "local",
        "status": status,
        "groupKey": fingerprint,
        "groupLabels": labels,
        "commonLabels": labels,
        "commonAnnotations": {},
        "externalURL": "",
        "truncatedAlerts": 0,
        "alerts": [item],
    }


class Alerts:
    """One poller per volume. Commit state and ordered outbound effects before attempting HTTP."""

    def __init__(self, path, limits):
        self.db = sqlite3.connect(path)
        self.limits = limits
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS checks (
                projection TEXT, reason TEXT, candidate INTEGER, streak INTEGER, started INTEGER,
                PRIMARY KEY (projection, reason));
            CREATE TABLE IF NOT EXISTS outbox (id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS gaps (projection TEXT PRIMARY KEY, dead INTEGER, coverage INTEGER, seen INTEGER);
        """)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.db.close()

    def _observe(self, name, reason, alarm, now):
        previous = self.db.execute(
            "SELECT candidate,streak,started FROM checks WHERE projection=? AND reason=?",
            (name, reason),
        ).fetchone() or (False, 0, 0)
        candidate, streak, start = previous
        streak = min(2, streak + 1) if candidate == alarm else 1
        if streak == 2 and alarm != bool(start):
            body = notification(name, reason, now if alarm else start, 0 if alarm else now)
            self.db.execute("INSERT INTO outbox(body) VALUES (?)", (json.dumps(body),))
            start = now if alarm else 0
        self.db.execute(
            "INSERT OR REPLACE INTO checks VALUES (?,?,?,?,?)", (name, reason, alarm, streak, start)
        )

    def poll(self, readings, now, send):
        with self.db:
            for name, m in readings.items():
                unknown = m is None or m["lag"] < 0
                self._observe(name, "telemetry", unknown, now)
                if m is None:
                    continue
                dead, flag, seen = self.db.execute(
                    "SELECT dead,coverage,seen FROM gaps WHERE projection=?", (name,)
                ).fetchone() or (0, 0, 0)
                if m["dead_letters"] > dead or m["coverage_gap"] > flag:
                    seen = now
                self.db.execute(
                    "INSERT OR REPLACE INTO gaps VALUES (?,?,?,?)",
                    (name, m["dead_letters"], m["coverage_gap"], seen),
                )
                stale = not 0 <= m["heartbeat_seconds"] <= self.limits.heartbeat_seconds
                recent_gap = max(seen, m["gap_at"])
                repeated = m["repeated_db_error_at"]
                checks = {
                    "depth": m["depth"] >= self.limits.depth,
                    "heartbeat": stale,
                    "oldest": m["oldest_seconds"] >= self.limits.oldest_seconds,
                    "gap": bool(recent_gap and now - recent_gap <= self.limits.window),
                }
                if m["lag"] >= 0:
                    checks["lag"] = m["lag"] >= self.limits.lag
                if repeated and now - repeated <= self.limits.window:
                    checks["writes"] = True
                elif not stale:
                    checks["writes"] = False
                for reason, alarm in checks.items():
                    self._observe(name, reason, alarm, now)
        for row, body in self.db.execute(
            "SELECT id,body FROM outbox ORDER BY id LIMIT 32"
        ).fetchall():
            try:
                send(json.loads(body))
            except OSError:
                break
            with self.db:
                self.db.execute("DELETE FROM outbox WHERE id=?", (row,))

    def export(self, path, metrics, now):
        lines = [f"ajazz_projection_sample_timestamp_seconds {now}"]
        for name, reading in metrics.items():
            for key, value in (reading or {}).items():
                lines.append(f'ajazz_projection_{key}{{projection="{name}"}} {value}')
        for name, reason, start in self.db.execute(
            "SELECT projection,reason,started FROM checks ORDER BY projection,reason"
        ):
            lines.append(
                f'ajazz_projection_alarm{{projection="{name}",reason="{reason}"}} {int(bool(start))}'
            )
        (queued,) = self.db.execute("SELECT count(*) FROM outbox").fetchone()
        lines.append(f"ajazz_projection_notifications_pending {queued}")
        temp = path.with_suffix(".tmp")
        temp.write_text("\n".join(lines) + "\n")
        temp.replace(path)


def main():
    from ajazz_workbench.projection_receiver import send

    state = Path("/var/lib/alerts")
    limits = Limits(
        **{
            field: int(
                os.getenv(
                    "ALERT_" + field.upper() + ("_SECONDS" if field == "window" else ""), default
                )
            )
            for field, default in vars(Limits()).items()
        }
    )
    interval = int(os.getenv("ALERT_INTERVAL_SECONDS", "5"))
    if min(vars(limits).values()) <= 0 or not 0 < interval <= limits.window / 2:
        raise SystemExit("invalid projection alert timing or threshold")
    enterprise = os.environ["DINGTALK_CORP_ID"].strip()
    if not enterprise:
        raise SystemExit("missing projection scope")
    with (
        (state / "poller.lock").open("a") as lock,
        Alerts(state / "alerts.db", limits) as alerts,
        Redis.from_url(
            os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2
        ) as redis,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            metrics = sample(redis, enterprise, Path("/run/projection"))
            now = int(time.time())
            alerts.poll(metrics, now, send)
            alerts.export(state / "projection.prom", metrics, now)
            time.sleep(interval)


if __name__ == "__main__":
    main()
