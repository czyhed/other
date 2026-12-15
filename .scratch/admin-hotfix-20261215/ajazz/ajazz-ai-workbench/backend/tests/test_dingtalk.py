import io
import json
import logging
from dataclasses import dataclass, field
from functools import partial
from http.client import HTTPSConnection
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from ajazz_workbench import dingtalk
from ajazz_workbench.dingtalk import (
    DingTalkProvider,
    ProviderDenied,
    ProviderUnavailable,
    VerifiedDepartment,
)


@pytest.fixture
def provider():
    return DingTalkProvider(
        "app-fixture", "fixture-secret", "ding-corp", "https://app.test/callback"
    )


@dataclass
class Wire:
    replies: list = field(
        default_factory=lambda: [
            (
                200,
                {
                    "accessToken": "user-token-fixture",
                    "refreshToken": "fixture-refresh",
                    "expireIn": 7200,
                    "corpId": "ding-corp",
                },
            ),
            (200, {"nick": "Employee", "openId": "open-id", "unionId": "union-id"}),
            (200, {"accessToken": "app/token+fixture=", "expireIn": 7200}),
        ]
    )
    directory: bytes = (
        b'{"errcode":0,"errmsg":"ok","result":{"contact_type":0,"userid":"staff-07"}}'
    )
    detail: dict = field(
        default_factory=lambda: {
            "errcode": 0,
            "result": {
                "userid": "staff-07",
                "unionid": "union-id",
                "active": True,
                "name": " 林雨 ",
            },
        }
    )
    department: dict = field(
        default_factory=lambda: {
            "errcode": 0,
            "errmsg": "ok",
            "result": {"dept_id": 901, "name": " 质检部 ", "parent_id": 1},
        }
    )
    directory_status: int = 200
    requests: list = field(default_factory=list)
    directory_requests: list = field(default_factory=list)
    request_bytes: bytearray = field(default_factory=bytearray)

    def respond(self, request):
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        if isinstance(body, bytes):
            return httpx.Response(status, content=body)
        return httpx.Response(status, json=body)

    def sendall(self, data):
        self.request_bytes.extend(data)

    def makefile(self, mode):
        self.directory_requests.append(bytes(self.request_bytes))
        self.request_bytes.clear()
        reply = [self.directory, self.detail, self.department][len(self.directory_requests) - 1]
        data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        headers = (
            f"HTTP/1.1 {self.directory_status} Fixture\r\n"
            f"Content-Length: {len(data)}\r\nContent-Type: application/json\r\n\r\n"
        )
        return io.BytesIO(headers.encode() + data)

    def close(self):
        pass


@pytest.fixture
def wire(monkeypatch):
    wire = Wire()
    monkeypatch.setattr(
        dingtalk,
        "AsyncClient",
        partial(httpx.AsyncClient, transport=httpx.MockTransport(wire.respond)),
    )

    def connect(connection):
        assert connection.host == "oapi.dingtalk.com"
        assert connection.port == 443
        connection.sock = wire

    monkeypatch.setattr(HTTPSConnection, "connect", connect)
    return wire


def test_authorization_url(provider):
    state = "state+has&reserved=characters"
    url = urlsplit(provider.authorization_url(state))
    assert (url.scheme, url.netloc, url.path) == ("https", "login.dingtalk.com", "/oauth2/auth")
    assert parse_qs(url.query) == {
        "client_id": ["app-fixture"],
        "redirect_uri": ["https://app.test/callback"],
        "response_type": ["code"],
        "scope": ["openid corpid"],
        "prompt": ["consent"],
        "corpId": ["ding-corp"],
        "state": [state],
    }


async def test_returns_roster_union_id_after_directory_verification(provider, wire, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    identity = await provider.employee_identity("auth-code-fixture")
    assert (identity.enterprise_id, identity.stable_user_id, identity.name) == (
        "ding-corp",
        "union-id",
        "林雨",
    )
    assert [(r.method, str(r.url)) for r in wire.requests] == [
        ("POST", "https://api.dingtalk.com/v1.0/oauth2/userAccessToken"),
        ("GET", "https://api.dingtalk.com/v1.0/contact/users/me"),
        ("POST", "https://api.dingtalk.com/v1.0/oauth2/accessToken"),
    ]
    grant, profile, app = wire.requests
    assert json.loads(grant.content) == {
        "clientId": "app-fixture",
        "clientSecret": "fixture-secret",
        "code": "auth-code-fixture",
        "grantType": "authorization_code",
    }
    assert profile.headers["x-acs-dingtalk-access-token"] == "user-token-fixture"
    assert "x-acs-dingtalk-access-token" not in app.headers
    assert json.loads(app.content) == {"appKey": "app-fixture", "appSecret": "fixture-secret"}
    request, detail = wire.directory_requests
    detail_headers, detail_body = detail.split(b"\r\n\r\n")
    assert detail_headers.startswith(b"POST /topapi/v2/user/get?")
    assert json.loads(detail_body) == {"userid": "staff-07"}
    headers, body = request.split(b"\r\n\r\n")
    assert headers.split(b"\r\n")[0] == (
        b"POST /topapi/user/getbyunionid?access_token=app%2Ftoken%2Bfixture%3D HTTP/1.1"
    )
    assert b"Content-Type: application/json" in headers
    assert json.loads(body) == {"unionid": "union-id"}
    output = capsys.readouterr()
    logs = caplog.text + output.out + output.err
    for confidential in (
        "app/token+fixture=",
        "app%2Ftoken",
        "fixture-secret",
        "user-token-fixture",
        "auth-code-fixture",
    ):
        assert confidential not in logs


async def test_single_directory_department_is_verified_by_id(provider, wire):
    wire.detail["result"]["dept_id_list"] = [901]
    identity = await provider.employee_identity("code")
    assert identity.department == VerifiedDepartment("901", "质检部")
    headers, body = wire.directory_requests[-1].split(b"\r\n\r\n")
    assert headers.startswith(b"POST /topapi/v2/department/get?")
    assert json.loads(body) == {"dept_id": 901}


@pytest.mark.parametrize(
    "ids", [[], [901, 902], [901, 901], [True], ["901"], [0], [-1], [2**63], 901]
)
async def test_ambiguous_or_invalid_membership_never_selects_a_department(provider, wire, ids):
    wire.detail["result"]["dept_id_list"] = ids
    identity = await provider.employee_identity("code")
    assert identity.name == "林雨" and identity.department is None
    assert len(wire.directory_requests) == 2


@pytest.mark.parametrize(
    "reply",
    [
        {"errcode": 60011, "errmsg": "not authorized for this department"},
        {"errcode": 60121, "errmsg": "not found"},
        b"broken JSON",
        {"errcode": 0, "result": {"name": "质检部"}},
        {"errcode": 0, "result": {"dept_id": 902, "name": "质检部"}},
        {"errcode": 0, "result": {"dept_id": "901", "name": "质检部"}},
        {"errcode": 0, "result": {"dept_id": 901, "name": " "}},
        {"errcode": 0, "result": {"dept_id": 901, "name": "质检\n部"}},
        {"errcode": 0, "result": {"dept_id": 901, "name": "部" * 129}},
    ],
    ids=["forbidden", "not-found", "bad-json", "missing-id", "wrong-id", "string-id", "blank", "control", "too-long"],
)
async def test_department_lookup_failure_preserves_verified_identity(provider, wire, reply):
    wire.detail["result"]["dept_id_list"] = [901]
    wire.department = reply
    identity = await provider.employee_identity("code")
    assert (identity.enterprise_id, identity.stable_user_id, identity.name) == (
        "ding-corp", "union-id", "林雨",
    )
    assert identity.department is None
    assert len(wire.directory_requests) == 3


async def test_department_transport_timeout_does_not_reject_verified_employee(
    provider, wire, monkeypatch
):
    wire.detail["result"]["dept_id_list"] = [901]
    connect = HTTPSConnection.connect

    def timeout_on_department(connection):
        if len(wire.directory_requests) == 2:
            raise TimeoutError("synthetic department timeout")
        connect(connection)

    monkeypatch.setattr(HTTPSConnection, "connect", timeout_on_department)
    identity = await provider.employee_identity("code")
    assert identity.name == "林雨" and identity.department is None


@pytest.mark.parametrize(
    "grant",
    [
        {"accessToken": "user-token-fixture", "corpId": "other-corp"},
        {"accessToken": "user-token-fixture"},
    ],
)
async def test_requires_server_verified_corp(provider, wire, grant):
    wire.replies[0] = (200, grant)
    with pytest.raises(ProviderDenied):
        await provider.employee_identity("code")
    assert len(wire.requests) == 1
    assert not wire.directory_requests


@pytest.mark.parametrize(
    ("stage", "reply", "error"),
    [
        (0, (400, {"code": "invalidParameter.authCode", "message": "expired"}), ProviderDenied),
        (0, (429, {"code": "Throttling"}), ProviderUnavailable),
        (0, httpx.ConnectTimeout("timeout"), ProviderUnavailable),
        (
            0,
            (200, {"corpId": "ding-corp", "accessToken": "header\r\ninjection"}),
            ProviderUnavailable,
        ),
        (1, (200, {"openId": "open", "userid": "untrusted"}), ProviderUnavailable),
        (1, (200, b"broken JSON"), ProviderUnavailable),
        (2, (200, {"expiresIn": 7200}), ProviderUnavailable),
        (2, (503, {}), ProviderUnavailable),
    ],
)
async def test_upstream_failures_stop_exchange(provider, wire, stage, reply, error):
    wire.replies[stage] = reply
    with pytest.raises(error):
        await provider.employee_identity("code")
    assert len(wire.requests) == stage + 1
    assert not wire.directory_requests


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ({"errcode": 60121, "errmsg": "user not found"}, ProviderDenied),
        ({"errcode": 0, "result": {"contact_type": 1, "userid": "external"}}, ProviderDenied),
        ({"errcode": 40014, "errmsg": "invalid access_token"}, ProviderUnavailable),
        ({"errcode": 0, "result": {"userid": "ambiguous"}}, ProviderUnavailable),
        ({"errcode": 0, "result": {"contact_type": False, "userid": "wrong"}}, ProviderUnavailable),
        ({"errcode": 0, "result": {"contact_type": 0, "userid": ""}}, ProviderUnavailable),
    ],
)
async def test_directory_must_confirm_internal_identity(provider, wire, reply, error):
    wire.directory = json.dumps(reply).encode()
    with pytest.raises(error):
        await provider.employee_identity("code")


@pytest.mark.parametrize(
    ("key", "bad", "error"),
    [
        ("name", "", ProviderUnavailable),
        ("name", "a" * 129, ProviderUnavailable),
        ("name", "A\nB", ProviderUnavailable),
        ("name", chr(0x202E) + "Alias", ProviderUnavailable),
        ("active", False, ProviderDenied),
        ("active", 1, ProviderUnavailable),
        ("unionid", "different", ProviderDenied),
        ("userid", "different", ProviderDenied),
    ],
)
async def test_requires_consistent_active_directory_profile(provider, wire, key, bad, error):
    wire.detail["result"][key] = bad
    with pytest.raises(error):
        await provider.employee_identity("code")


async def test_oversized_stable_identity_is_rejected_before_directory_lookup(provider, wire):
    uid = "a" * 257  # Same bound as the manual-entry unionId contract.
    wire.replies[1] = (200, {"unionId": uid})
    wire.detail["result"]["unionid"] = uid
    with pytest.raises(ProviderUnavailable):
        await provider.employee_identity("code")
    assert not wire.directory_requests


async def test_directory_http_error_does_not_expose_token(provider, wire, caplog):
    caplog.set_level(logging.DEBUG)
    wire.directory_status = 302
    with pytest.raises(ProviderUnavailable) as caught:
        await provider.employee_identity("code")
    assert len(wire.directory_requests) == 1
    assert "app%2Ftoken" not in str(caught.value) + caplog.text
