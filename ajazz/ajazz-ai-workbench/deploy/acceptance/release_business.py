"""Run the release business gate over loopback HTTPS, against an already-running isolated preview.

python3 -I release_business.py --origin https://127.0.0.1:PORT --state DIR --evidence DIR
State contains cert.pem (trusted fixture CA/cert), super.txt and admin.txt (owner-only credentials).
Never follows redirects, uses ambient proxies, starts services, or inserts audit/usage receipts.
"""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import secrets
import ssl
import stat
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import (
    HTTPCookieProcessor,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)
from uuid import UUID, uuid4

ADMIN = "/api/admin/"
EMP = "/api/workbench/"
MODELS = ("fixture/release-chat", "fixture/release-unpriced")
TENANT = "audit11-local"


class GateError(ValueError):
    """Safe-to-log error: no response bodies, cookies or query strings."""


def check(truth, reason):
    if not truth:
        raise GateError(reason)


def local_origin(value):
    check(
        re.fullmatch(r"https://127\.0\.0\.1:[0-9]{1,5}", value)
        and 1024 < urlsplit(value).port <= 65535,
        "expected bare loopback HTTPS origin with dedicated port",
    )
    return value


def private_input(path):
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), encoding="utf8"
    ) as fp:
        info = os.fstat(fp.fileno())
        check(
            stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "credentials must be private regular files owned by the current user",
        )
        value = fp.read(4097).rstrip("\r\n")
        check(12 <= len(value) <= 4096 and value.isprintable(), "invalid local credential file")
        return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Reply:
    def __init__(self, response):
        self.status = response.status
        self.headers = response.headers
        self.content = response.read(4 * 1024 * 1024 + 1)
        check(len(self.content) <= 4 * 1024 * 1024, "oversize fixture response")

    def json(self):
        return json.loads(self.content)

    def rid(self):
        rid = self.headers.get("X-Request-ID", "")
        check(re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", rid), "missing HTTP request correlation")
        return rid


class Client:
    def __init__(self, origin, tls):
        self.origin = local_origin(origin)
        self.opener = build_opener(
            ProxyHandler({}),
            HTTPSHandler(context=tls),
            NoRedirect(),
            HTTPCookieProcessor(CookieJar()),
        )
        self.headers = {"Origin": origin}

    def call(self, method, path, status=200, data=None, query=None):
        check(
            path.startswith("/api/") and "?" not in path and "#" not in path,
            "invalid fixture endpoint",
        )
        url = self.origin + path + ("?" + urlencode(query) if query else "")
        request = Request(
            url,
            method=method,
            headers=self.headers | {"Content-Type": "application/json"},
            data=None if data is None else json.dumps(data).encode(),
        )
        try:
            response = self.opener.open(request, timeout=10)
        except HTTPError as exc:
            response = exc  # 3xx/4xx are expected on explicitly named paths only.
        with response:
            reply = Reply(response)
        allowed = status if isinstance(status, tuple) else (status,)
        check(reply.status in allowed, f"{method} {path}: HTTP {reply.status}; expected {allowed}")
        return reply


def verify_usage(row, model, call_id, request_id, employee_id, department_id):
    expected = {
        "model_id": model,
        "call_id": call_id,
        "request_id": request_id,
        "employee_id": employee_id,
        "department_id": department_id,
        "status": "completed",
        "dispatched": True,
        "usage_status": "confirmed",
        "input_tokens": 5,
        "output_tokens": 3,
        "total_tokens": 8,
    }
    for name, value in expected.items():
        check(row.get(name) == value, f"linked usage mismatch: {name}")
    fields = ("input_usd_per_million", "output_usd_per_million", "cost_usd")
    if model == MODELS[0]:
        check(row.get("price_version") == "release-v1", "incorrect price version")
        for key, expected in zip(fields, ("2", "4", "0.000022")):
            check(
                isinstance(row.get(key), str) and Decimal(row[key]) == Decimal(expected),
                f"incorrect {key}",
            )
    else:
        check(
            model == MODELS[1]
            and all(k in row and row[k] is None for k in (*fields, "price_version")),
            "unpriced call must retain null rates/version/amount",
        )


def verify_group(metric, identity, model):
    check(
        metric["group_id"] == identity
        and metric["dispatched_calls"] == 1
        and metric["confirmed_tokens"] == 8
        and metric["unpriced_calls"] == int(model == MODELS[1]),
        "aggregate attribution, count or tokens mismatch",
    )
    cost = metric["cost_usd"]
    if model == MODELS[0]:
        check(
            isinstance(cost, str) and Decimal(cost) == Decimal("0.000022"),
            "aggregate priced amount mismatch",
        )
    else:
        check(model == MODELS[1] and cost is None, "unpriced aggregate must retain a null amount")


def admin_login(client, username, secret, role):
    entered = client.call(
        "POST", ADMIN + "auth/login", data={"username": username, "password": secret}
    )
    client.headers["X-CSRF-Token"] = entered.json()["csrf_token"]
    check(client.call("GET", ADMIN + "auth/me").json()["role"] == role, "wrong session role")
    return entered


def employee_login(client):
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    redirect = "http://127.0.0.1:54321/callback"  # Protocol handoff only: never fetched.
    state = uuid4().hex
    start = client.call(
        "GET",
        EMP + "auth/authorize",
        302,
        query={
            "state": state,
            "redirect_uri": redirect,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        },
    )
    location = urlsplit(start.headers["Location"])
    check(
        location.scheme + "://" + location.netloc == client.origin
        and location.path == EMP + "auth/callback",
        "employee redirect did not point to the isolated local directory",
    )
    params = parse_qs(location.query, strict_parsing=True)
    check(
        set(params) == {"state", "authCode"} and all(len(v) == 1 for v in params.values()),
        "invalid fixture callback",
    )
    end = client.call("GET", location.path, 303, query={k: v[0] for k, v in params.items()})
    loc = urlsplit(end.headers["Location"])
    parts = parse_qs(loc.query)
    check(
        loc._replace(query="").geturl() == redirect
        and parts.get("state") == [state]
        and len(parts.get("code", [])) == 1,
        "invalid employee handoff",
    )
    session = client.call(
        "POST",
        EMP + "auth/exchange",
        data={
            "code": parts["code"][0],
            "state": state,
            "redirect_uri": redirect,
            "code_verifier": verifier,
        },
    )
    client.headers["Authorization"] = "Bearer " + session.json()["access_token"]
    return client.call("GET", EMP + "me").json()


def wait_until(read, label, seconds=45):
    until = time.monotonic() + seconds
    while True:
        value = read()
        if value is not None:
            return value
        check(time.monotonic() < until, "timed out waiting for " + label)
        time.sleep(0.35)


def skill_package():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(
            "SKILL.md",
            "---\nname: release-helper\ndescription: Local release check\n---\nFixture document.\n",
        )
    return buf.getvalue()


def run(origin, state, record, backup_operation=None):
    root_secret, operator_secret = (
        private_input(state / name) for name in ("super.txt", "admin.txt")
    )
    check(root_secret != operator_secret, "fixture role credentials must be distinct")
    tls = ssl.create_default_context(cafile=str(state / "cert.pem"))
    root, operator, employee = [Client(origin, tls) for _ in range(3)]
    root.call("GET", ADMIN + "audit", 401)
    root_login = admin_login(root, "release-super", root_secret, "superadmin")
    existing = root.call("GET", ADMIN + "accounts", query={"page_size": 100}).json()["items"]
    if not any(r["username"] == "release-admin" for r in existing):
        root.call(
            "POST",
            ADMIN + "accounts",
            201,
            {"username": "release-admin", "password": operator_secret},
        )
    ordinary_login = admin_login(operator, "release-admin", operator_secret, "admin")
    catalog = operator.call("GET", ADMIN + "models").json()
    check(
        sorted(model["id"] for model in catalog["items"]) == sorted(MODELS),
        "ordinary calls filter did not receive both fixture models",
    )
    record("ordinary_catalog", http=200, models=sorted(MODELS))
    operator.call("GET", ADMIN + "audit", 403)
    operator.call("GET", ADMIN + "accounts", 403)
    record(
        "roles", anonymous_audit=401, ordinary_audit=403, ordinary_accounts=403, super_accounts=200
    )

    profile = employee_login(employee)
    person = str(UUID(profile["id"]))
    check(
        profile["workspace_id"] == person
        and {m["id"] for m in profile["model_policy"]["models"]} == set(MODELS),
        "employee did not receive fixture workspace and model policy",
    )
    roster = operator.call("GET", ADMIN + "employees", query={"page_size": 100}).json()["items"]
    (entry,) = [r for r in roster if r["id"] == person and r["verification_status"] == "verified"]
    department = str(UUID(entry["department_id"]))
    expected = {(None, "backup", "success"): ("system", "system")} if backup_operation else {}

    def expect(response, category, action, result, role):
        key = (response.rid(), action, result)
        expected[key] = (category, role)
        return key

    expect(root_login, "auth", "login", "success", "superadmin")
    expect(ordinary_login, "auth", "login", "success", "admin")
    revision = operator.call("GET", ADMIN + "gateway/policy").json()["revision"]
    governed = operator.call(
        "POST",
        ADMIN + "gateway/test",
        data={
            "expected_revision": revision,
            "field": "message",
            "text": "Local release governance sample.",
        },
    )
    check(governed.json()["revision"] == revision, "governance test used wrong revision")
    expect(governed, "system", "admin_gateway_test", "success", "admin")

    content = skill_package()
    package = {
        "version": "r-" + uuid4().hex,
        "package_base64": base64.b64encode(content).decode(),
    }
    mine = employee.call("POST", EMP + "skills/submissions", 201, package)
    sid = str(UUID(mine.json()["id"]))
    review = ADMIN + "skills/submissions/" + sid
    check(
        mine.json()["status"] == "pending" and mine.json()["release_id"] is None,
        "employee upload bypassed review",
    )
    for action in ("upload_skill", "scan_skill"):
        expect(mine, "skill", action, "success", "employee")
    check(
        operator.call("GET", review + "/package").content == content,
        "review bytes differ from submitted bytes",
    )
    admin_upload = root.call(
        "POST", ADMIN + "skills", 201, package | {"department_ids": [department]}
    )
    check(admin_upload.json()["status"] == "pending", "admin upload bypassed review")
    reject_path = ADMIN + "skills/submissions/" + str(UUID(admin_upload.json()["id"]))
    rejected = operator.call(
        "POST", reject_path + "/reject", data={"reason": "Fixture revision requested"}
    )
    check(rejected.json()["status"] == "rejected", "submission rejection missing")
    expect(rejected, "skill", "reject_skill", "success", "admin")
    for step, action in (
        ("content-review", "review_skill_content"),
        ("security-review", "review_skill_security"),
    ):
        reviewed = operator.call("POST", review + "/" + step, data={"passed": True})
        expect(reviewed, "skill", action, "success", "admin")
    published = root.call(
        "POST", review + "/publish", data={"department_ids": [department]}
    )
    resource = str(UUID(published.json()["release_id"]))
    expect(published, "skill", "publish_skill", "success", "superadmin")
    download_path = EMP + "skills/" + resource + "/download"
    downloaded = employee.call("GET", download_path)
    check(
        downloaded.content == content,
        "downloaded skill does not match published package",
    )
    expect(downloaded, "skill", "download_skill", "success", "employee")
    withdrawn = root.call("POST", ADMIN + "skills/" + resource + "/withdraw")
    expect(withdrawn, "skill", "withdraw_skill", "success", "superadmin")
    denied = employee.call("GET", download_path, 404)
    expect(denied, "skill", "download_skill", "failure", "employee")

    calls = {}
    for model in MODELS:
        cid = str(uuid4())
        result = employee.call(
            "POST",
            EMP + "gateway/calls",
            data={
                "model_id": model,
                "task_id": str(uuid4()),
                "call_id": cid,
                "session_ref": person,
                "model_policy_version": profile["model_policy"]["version"],
                "source": "text",
                "capability": {"text": True},
                "payload": {"prompt": "Local release check."},
            },
        )
        check(result.json()["state"] == "completed", "gateway call did not complete")
        key = expect(result, "model", "model_call", "completed", "employee")
        calls[key] = (cid, model)

    # Each scan pins its own snapshot. Match fresh business request IDs, never arbitrary old rows.
    def observed():
        hits = {}
        page = root.call("GET", ADMIN + "audit", query={"page_size": 100}).json()
        for index in range(1, (page["total"] + 99) // 100 + 1):
            if index > 1:
                page = root.call(
                    "GET",
                    ADMIN + "audit",
                    query={"page_size": 100, "page": index, "through": page["through"]},
                ).json()
            for row in page["items"]:
                key = (row["request_id"], row["action"], row["result"])
                if key in expected:
                    if (
                        key[1] == "backup"
                        and row["detail_json"].get("operation_id") != backup_operation
                    ):
                        continue
                    check(key not in hits, "duplicate projected audit outcome")
                    check(
                        (row["category"], row["actor_role"]) == expected[key]
                        and row["detail_json"]["enterprise_id"] == TENANT,
                        "audit attribution mismatch",
                    )
                    if key in calls:
                        check(
                            row["resource_id"] == calls[key][1]
                            and row["detail_json"].get("request_id") == key[0],
                            "model summary lost correlation",
                        )
                    if key[1] in ("publish_skill", "withdraw_skill") or (
                        key[1:] == ("download_skill", "success")
                    ):
                        check(row["resource_id"] == resource, "wrong skill resource")
                    hits[key] = row
        return hits if hits.keys() == expected.keys() else None

    rows = wait_until(observed, "audit projection of current auth/skill/model/system requests")
    for key, row in rows.items():
        path = ADMIN + "audit/" + str(int(row["id"]))
        check(root.call("GET", path).json() == row, "superadmin audit detail differs from listing")
        record(
            "audit_detail",
            category=row["category"],
            action=row["action"],
            role=row["actor_role"],
            result=row["result"],
            audit_id=row["id"],
            request_id=row["request_id"],
        )
        if key not in calls:
            continue
        operator.call("GET", path, 403)
        operator.call("GET", path + "/call", 403)

        def linked(path=path):
            detail = root.call("GET", path + "/call", (200, 404))
            if detail.status == 200 and detail.json()["status"] != "started":
                return detail.json()
            return None

        call = wait_until(linked, "linked usage projection")
        cid, model = calls[key]
        verify_usage(call, model, cid, key[0], person, department)
        listing = operator.call("GET", ADMIN + "calls", query={"call_id": cid}).json()
        check(
            listing["total"] == 1 and listing["items"] == [call],
            "ordinary usage list did not match linked call",
        )
        # Pin a window around this call's own server timestamp for deterministic re-runs.
        start = datetime.fromisoformat(call["started_at"].replace("Z", "+00:00"))
        for group, identity in (("employee", person), ("department", department)):
            summary = operator.call(
                "GET",
                ADMIN + "usage",
                query={
                    "from": start.isoformat(),
                    "to": (start + timedelta(microseconds=1)).isoformat(),
                    "group_by": group,
                    "employee_id": person,
                    "department_id": department,
                    "model_id": model,
                },
            ).json()
            (metric,) = [r for r in summary["items"] if r["group_id"] == identity]
            verify_group(metric, identity, model)
            record(
                "usage_group",
                call_id=cid,
                group_by=group,
                group_id=identity,
                model=model,
                dispatched_calls=metric["dispatched_calls"],
                tokens=metric["confirmed_tokens"],
                unpriced_calls=metric["unpriced_calls"],
                cost_usd=metric["cost_usd"],
            )
        record(
            "linked_usage",
            call_id=cid,
            request_id=key[0],
            model=model,
            audit_id=row["id"],
            tokens=call["total_tokens"],
            cost_usd=call["cost_usd"],
            price_version=call["price_version"],
            employee_and_department_groups=True,
            ordinary_calls=200,
            ordinary_audit_detail=403,
            ordinary_link=403,
        )
    for client in (operator, root):
        client.call("POST", ADMIN + "auth/logout", 204)
        client.call("GET", ADMIN + "auth/me", 401)
    record("complete", categories=["skill", "auth", "model", "system"], linked_calls=len(calls))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--origin", required=True, type=local_origin)
    p.add_argument("--state", required=True, type=Path)
    p.add_argument("--backup-operation", type=UUID)
    p.add_argument("--evidence", required=True, type=Path)
    args = p.parse_args()
    args.evidence.mkdir(mode=0o700, parents=True, exist_ok=True)
    filename = args.evidence / ("business-" + uuid4().hex + ".jsonl")
    with filename.open("x", encoding="utf8") as fp:

        def record(step, **details):
            line = json.dumps(
                {"at": datetime.now(timezone.utc).isoformat(), "step": step, **details}
            )
            fp.write(line + "\n")
            fp.flush()

        try:
            run(
                args.origin,
                args.state,
                record,
                str(args.backup_operation) if args.backup_operation else None,
            )
        except Exception as exc:  # noqa: BLE001 -- never log response content or credential-bearing URLs
            reason = str(exc) if isinstance(exc, GateError) else type(exc).__name__
            record("failed", reason=reason)
            print("FAIL:", reason, file=sys.stderr)
            return 1
    print(
        "PASS: four HTTP audit categories, both roles and priced/unpriced linked calls;", filename
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
