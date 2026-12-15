"""Offline HTTP contract between the desktop login flow and the shared FastAPI app."""

import base64
import hashlib
import socket
from collections.abc import Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from ajazz_workbench.config import Settings
from ajazz_workbench.dingtalk import VerifiedEmployee
from ajazz_workbench.models import Base, Department, Employee, EmploymentStatus, EnterpriseIdentity
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

AUTHORIZE = "/api/workbench/auth/authorize"
CALLBACK = "/api/workbench/auth/callback"
EXCHANGE = "/api/workbench/auth/exchange"
LOGOUT = "/api/workbench/auth/logout"
ME = "/api/workbench/me"
REDIRECT = "http://127.0.0.1:54821/callback"
DESKTOP_STATE = "D" * 43
VERIFIER = "V" * 43
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
)
BINDING = {
    "redirect_uri": REDIRECT,
    "state": DESKTOP_STATE,
    "code_challenge": CHALLENGE,
    "code_challenge_method": "S256",
}
CORP = "test-enterprise"
USER = "test-provider-user"
PROVIDER_CODE = "test-provider-code"


class FakeProvider:
    def __init__(self):
        self.codes = []

    def authorization_url(self, state: str) -> str:
        return "https://provider.invalid/authorize?" + urlencode({"state": state})

    async def employee_identity(self, code: str) -> VerifiedEmployee:
        self.codes.append(code)
        assert code == PROVIDER_CODE
        return VerifiedEmployee(CORP, USER, "通讯录员工")


class MemoryRedis:
    """Redis with decoded responses, atomic GETDEL and manually advanced expiry."""

    def __init__(self):
        self.now = 0
        self.entries = {}
        self.writes = 0
        self.lose_next_claim = False

    async def set(self, key, value, *, nx=False, ex=None):
        assert nx is True and type(ex) is int and ex > 0, "auth records need NX and an expiry"
        if await self.get(key) is not None:
            return None
        self.entries[key] = (value, self.now + ex)
        self.writes += 1
        return True

    async def get(self, key):
        if key in self.entries:
            value, expires = self.entries[key]
            if self.now < expires:
                return value
            del self.entries[key]
        return None

    async def hmget(self, key, *fields):
        # The auth-only fixture has no stored first-login default.
        assert key == f"gateway:{CORP}:model-access"
        return [None] * len(fields)

    async def expire(self, key, seconds):
        value = await self.get(key)
        if value is None:
            return False
        self.entries[key] = (value, self.now + seconds)
        return True

    async def getdel(self, key):
        value = await self.get(key)
        self.entries.pop(key, None)
        if self.lose_next_claim:
            # Another client consumed the record after GET, before this GETDEL.
            self.lose_next_claim = False
            return None
        return value

    async def delete(self, *keys):
        removed = 0
        for key in keys:
            if await self.get(key) is not None:
                del self.entries[key]
                removed += 1
        return removed

    def advance_past_expiry(self):
        assert self.entries, "the previous step did not store an expiring record"
        self.now = max(expiry for _, expiry in self.entries.values()) + 1


class AsyncRosterSession:
    def __init__(self, session: Session):
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)

    @asynccontextmanager
    async def begin_nested(self):
        with self.session.begin_nested() as attempt:
            yield attempt

    async def commit(self):
        self.session.commit()

    async def rollback(self):
        self.session.rollback()


@dataclass
class Login:
    client: TestClient
    redis: MemoryRedis
    provider: FakeProvider
    roster: Session
    employee: Employee
    substitute: Employee
    identity: EnterpriseIdentity

    def authorize(self, state=DESKTOP_STATE):
        response = self.client.get(AUTHORIZE, params={**BINDING, "state": state})
        assert response.is_redirect
        location = urlsplit(response.headers["location"])
        assert (location.scheme, location.netloc, location.path) == (
            "https",
            "provider.invalid",
            "/authorize",
        )
        cookies = SimpleCookie()
        for value in response.headers.get_list("set-cookie"):
            cookies.load(value)
        assert any(
            cookie["secure"] and cookie["httponly"] and cookie["samesite"].lower() == "lax"
            for cookie in cookies.values()
        )
        (server_state,) = parse_qs(location.query)["state"]
        assert server_state and server_state != state
        return server_state

    def callback(self, server_state):
        return self.client.get(CALLBACK, params={"authCode": PROVIDER_CODE, "state": server_state})

    def grant(self, server_state=None, *, state=DESKTOP_STATE):
        query = desktop_redirect(self.callback(server_state or self.authorize(state)), state)
        assert query.keys() == {"state", "code"}
        (code,) = query["code"]
        assert code and code != PROVIDER_CODE
        return {
            "code": code,
            "state": state,
            "redirect_uri": REDIRECT,
            "code_verifier": VERIFIER,
        }

    def token(self, grant):
        response = self.client.post(EXCHANGE, json=grant)
        assert response.status_code == 200
        data = response.json()
        assert data["token_type"] == "Bearer" and data["expires_in"] == 1800
        token = data["access_token"]
        assert isinstance(token, str) and token and token not in {grant["code"], PROVIDER_CODE}
        return token

    def me(self, token):
        return self.client.get(ME, headers={"Authorization": f"Bearer {token}"})

    def update_roster(self, change):
        if change == "unmapped":
            self.roster.delete(self.identity)
        elif change == "other-enterprise":
            self.roster.delete(self.identity)
            dept = Department(enterprise_id="other-test-corp", external_id="unit", name="其他部门")
            self.roster.add(dept)
            self.roster.flush()
            other = Employee(
                enterprise_id=dept.enterprise_id,
                department_id=dept.id,
                name="其他企业员工",
                status=EmploymentStatus.ACTIVE,
            )
            self.roster.add(other)
            self.roster.flush()
            self.roster.add(
                EnterpriseIdentity(
                    provider="dingtalk",
                    enterprise_id=dept.enterprise_id,
                    stable_user_id=USER,
                    employee_id=other.id,
                )
            )
        elif change == "unverified":
            self.roster.refresh(self.identity)
            self.identity.verified_at = None
        elif change == "rebound":
            self.identity.employee_id = self.substitute.id
        else:
            self.employee.status = EmploymentStatus(change)
        self.roster.commit()


def desktop_redirect(response, state=DESKTOP_STATE):
    assert response.is_redirect
    location = urlsplit(response.headers["location"])
    assert location._replace(query="").geturl() == REDIRECT
    query = parse_qs(location.query, keep_blank_values=True, strict_parsing=True)
    assert query["state"] == [state]
    return query


@pytest.fixture
def login(tmp_path, monkeypatch) -> Iterator[Login]:
    # db/main initialize settings at import time. Never look for dotenv in the checkout.
    monkeypatch.chdir(tmp_path)

    def no_network(*args, **kwargs):
        pytest.fail("workbench auth HTTP tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    from ajazz_workbench.api.routes import workbench_auth as auth
    from ajazz_workbench.main import api, app

    settings = Settings(
        _env_file=None,
        dingtalk_app_key="offline-app",
        dingtalk_app_secret="offline-secret",
        dingtalk_callback_url="https://service.invalid" + CALLBACK,
        dingtalk_corp_id=CORP,
    )
    redis, provider = MemoryRedis(), FakeProvider()
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False, "autocommit": False},
    )
    try:
        Base.metadata.create_all(engine)
        with Session(engine, expire_on_commit=False) as roster:
            department = Department(enterprise_id=CORP, external_id="unit", name="测试部门")
            roster.add(department)
            roster.flush()
            employee, substitute = (
                Employee(
                    enterprise_id=CORP,
                    department_id=department.id,
                    name=name,
                    status=EmploymentStatus.ACTIVE,
                )
                for name in ("测试员工", "同部门另一员工")
            )
            roster.add_all([employee, substitute])
            roster.flush()
            identity = EnterpriseIdentity(
                provider="dingtalk",
                enterprise_id=CORP,
                stable_user_id=USER,
                employee_id=employee.id,
            )
            roster.add(identity)
            roster.commit()

            async def get_test_db():
                with Session(engine) as session:
                    yield AsyncRosterSession(session)

            for dep, replacement in (
                (auth.get_settings, lambda: settings),
                (auth.get_provider, lambda: provider),
                (auth.get_redis_client, lambda: redis),
                (auth.get_db_session, get_test_db),
            ):
                monkeypatch.setitem(api.dependency_overrides, dep, replacement)
            # No lifespan: all resource dependencies above belong to this test.
            client = TestClient(app, base_url="https://service.invalid", follow_redirects=False)
            try:
                yield Login(client, redis, provider, roster, employee, substitute, identity)
            finally:
                client.close()
    finally:
        engine.dispose()


def test_logout_revokes_only_presented_session_across_two_employees(login, monkeypatch):
    token_a = login.token(login.grant())
    other_session_a = login.token(login.grant(state="second-device"))

    async def second_employee(_code):
        return VerifiedEmployee(CORP, "offline-second-user", "测试员工乙")

    monkeypatch.setattr(login.provider, "employee_identity", second_employee)
    token_b = login.token(login.grant(state="second-employee"))
    for _ in range(2):
        result = login.client.post(LOGOUT, headers={"Authorization": f"Bearer {token_a}"})
        assert result.status_code == 204 and result.content == b""
        assert result.headers["cache-control"] == "no-store"
        assert login.me(token_a).status_code == 401
    profile_a = login.me(other_session_a).json()
    profile_b = login.me(token_b).json()
    assert (profile_a["name"], profile_a["department"]) == ("测试员工", "测试部门")
    assert (profile_b["name"], profile_b["department"]) == ("测试员工乙", "待分配")
    assert profile_a["workspace_id"] != profile_b["workspace_id"]


@pytest.mark.parametrize("change", ["disabled", "expired"])
def test_logout_after_disable_or_expiry(login, change):
    token = login.token(login.grant())
    if change == "disabled":
        login.update_roster("disabled")
        assert login.me(token).status_code == 403
    else:
        login.redis.advance_past_expiry()
        assert login.me(token).status_code == 401
    response = login.client.post(LOGOUT, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 204
    assert login.me(token).status_code == 401


def test_logout_rejects_missing_or_ambiguous_bearer(login):
    token = login.token(login.grant())
    authorization = ("Authorization", f"Bearer {token}")
    for headers in ([], [("Authorization", "Bearer malformed")], [authorization, authorization]):
        response = login.client.post(LOGOUT, headers=headers)
        assert response.status_code == 401 and response.json() == {"error": "invalid_token"}
    assert login.me(token).status_code == 200


def test_logout_storage_failure_does_not_confirm_or_echo_credentials(login, monkeypatch):
    from redis.exceptions import RedisError

    token = login.token(login.grant())

    async def unavailable(*_keys):
        raise RedisError("offline-storage-detail")

    monkeypatch.setattr(login.redis, "delete", unavailable)
    response = login.client.post(LOGOUT, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 503 and response.json() == {"error": "service_unavailable"}
    assert login.me(token).status_code == 200


@pytest.mark.parametrize('cancelled', [False, True])
def test_https_desktop_scan_is_browser_bound_and_claimed_once(login, cancelled):
    prefix = '/api/workbench/auth/desktop/'
    start = login.client.post(prefix + 'start', json={'state': DESKTOP_STATE, 'code_challenge': CHALLENGE})
    assert start.status_code == 200
    ids = start.json()
    claim = {'request_id': ids['request_id'], 'code_verifier': VERIFIER}
    assert login.client.post(prefix + 'result', json=claim).status_code == 202
    page = login.client.get(prefix + 'open', params={'ticket': ids['browser_ticket']})
    assert page.status_code == 302 and not page.content
    assert ids['request_id'] not in page.headers['location']
    provider = urlsplit(page.headers['location'])
    assert provider.scheme == 'https'
    assert provider.netloc == 'provider.invalid'
    state = parse_qs(provider.query)['state'][0]
    assert login.client.get(prefix + 'open', params={'ticket': ids['browser_ticket']}).status_code == 400
    result = login.client.get(CALLBACK, params={'state': state, 'error': 'cancelled'}) if cancelled else login.callback(state)
    assert result.status_code == 200 and 'location' not in result.headers and '<input' not in result.text
    assert '127.0.0.1' not in result.text and ids['request_id'] not in result.text
    assert login.client.post(prefix + 'result', json={**claim,'code_verifier':'x'*43}).status_code == 400
    result = login.client.post(prefix + 'result', json=claim)
    if cancelled:
        assert result.status_code == 403 and result.json()['error'] == 'cancelled'
    else:
        assert result.status_code == 200 and login.me(result.json()['access_token']).status_code == 200
    assert login.client.post(prefix + 'result', json=claim).status_code == 400


def test_desktop_login_and_live_profile(login):
    server_state = login.authorize()
    invalid = login.callback(DESKTOP_STATE)
    assert invalid.status_code == 400 and "location" not in invalid.headers
    assert login.provider.codes == []

    grant = login.grant(server_state)
    assert login.provider.codes == [PROVIDER_CODE]
    replay = login.callback(server_state)
    assert replay.status_code == 400 and "location" not in replay.headers
    assert login.provider.codes == [PROVIDER_CODE]
    assert login.client.post(EXCHANGE, json={**grant, "state": server_state}).status_code == 400
    token = login.token(grant)
    assert login.client.post(EXCHANGE, json=grant).status_code == 400
    for name in ("测试员工", "当前姓名"):
        login.employee.name = name
        login.roster.commit()
        response = login.me(token)
        assert response.status_code == 200
        profile = response.json()
        assert (profile["id"], profile["name"], profile["department"]) == (
            str(login.employee.id),
            name,
            "测试部门",
        )


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("redirect_uri", "http://localhost:54821/callback"),
        ("redirect_uri", "http://127.0.0.1:80/callback"),
        ("redirect_uri", REDIRECT + "?extra=1"),
        ("redirect_uri", "https://example.invalid/callback"),
        ("state", ""),
        ("state", "has space"),
        ("code_challenge", "short"),
        ("code_challenge_method", "plain"),
    ],
)
def test_invalid_authorize(login, key, value):
    response = login.client.get(AUTHORIZE, params={**BINDING, key: value})
    assert response.status_code == 400 and "location" not in response.headers
    assert login.redis.writes == 0


@pytest.mark.parametrize("key", BINDING)
def test_authorize_rejects_duplicate_fields(login, key):
    response = login.client.get(AUTHORIZE, params=[*BINDING.items(), (key, BINDING[key])])
    assert response.status_code == 400 and "location" not in response.headers


@pytest.mark.parametrize(
    "ambiguous", ["missing-state", "missing-code", "state", "authCode", "code-alias", "error"]
)
def test_invalid_callback_cannot_redirect_or_verify_identity(login, ambiguous):
    state = login.authorize()
    params = [("state", state), ("authCode", PROVIDER_CODE)]
    if ambiguous == "missing-state":
        params.pop(0)
    elif ambiguous == "missing-code":
        params.pop()
    else:
        params.append(("code" if ambiguous == "code-alias" else ambiguous, "other"))
    response = login.client.get(CALLBACK, params=params)
    assert response.status_code == 400 and "location" not in response.headers
    assert not login.provider.codes


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("state", "S" * 43),
        ("redirect_uri", "http://127.0.0.1:54822/callback"),
        ("code_verifier", "W" * 43),
        ("code_verifier", "short"),
        ("code", "not-issued"),
    ],
)
def test_bad_exchange_binding_does_not_burn_valid_ticket(login, key, bad):
    grant = login.grant()
    response = login.client.post(EXCHANGE, json={**grant, key: bad})
    assert response.status_code == 400
    assert login.me(login.token(grant)).status_code == 200


def test_callback_requires_the_authorizing_browser(login):
    state = login.authorize()
    other_browser = TestClient(
        login.client.app, base_url="https://service.invalid", follow_redirects=False
    )
    try:
        response = other_browser.get(CALLBACK, params={"authCode": PROVIDER_CODE, "state": state})
    finally:
        other_browser.close()
    assert response.status_code == 400 and "location" not in response.headers
    assert not login.provider.codes
    assert login.me(login.token(login.grant(state))).status_code == 200


def test_user_denial_returns_only_error_to_desktop(login):
    state = login.authorize()
    before = login.redis.writes
    response = login.client.get(CALLBACK, params={"state": state, "error": "access_denied"})
    assert desktop_redirect(response) == {"state": [DESKTOP_STATE], "error": ["access_denied"]}
    assert not login.provider.codes and login.redis.writes == before
    replay = login.callback(state)
    assert replay.status_code == 400 and "location" not in replay.headers


def test_exchange_losing_atomic_claim_never_issues_session(login):
    grant = login.grant()
    before = login.redis.writes
    login.redis.lose_next_claim = True
    assert login.client.post(EXCHANGE, json=grant).status_code == 400
    assert not login.redis.lose_next_claim and login.redis.writes == before
    assert login.client.post(EXCHANGE, json=grant).status_code == 400


@pytest.mark.parametrize("stage", ["callback", "exchange", "me"])
def test_expired_records_rejected(login, stage):
    state = login.authorize()
    if stage == "callback":
        login.redis.advance_past_expiry()
        response = login.callback(state)
        assert response.status_code == 400 and "location" not in response.headers
        assert not login.provider.codes
        return
    grant = login.grant(state)
    if stage == "exchange":
        login.redis.advance_past_expiry()
        assert login.client.post(EXCHANGE, json=grant).status_code == 400
    else:
        token = login.token(grant)
        login.redis.advance_past_expiry()
        assert login.me(token).status_code == 401


@pytest.mark.parametrize("change", ["unmapped", "other-enterprise"])
def test_callback_provisions_only_verified_enterprise_and_reuses_workspace(login, change):
    login.update_roster(change)
    profile = login.me(login.token(login.grant())).json()
    assert profile["name"] == "通讯录员工" and profile["department"] == "待分配"
    assert profile["workspace_id"] == profile["id"] != str(login.employee.id)
    login.redis.advance_past_expiry()
    assert login.me(login.token(login.grant())).json() == profile
    assert (
        login.roster.query(Employee).filter_by(enterprise_id=CORP, name="通讯录员工").count() == 1
    )


def test_production_first_scan_provisions_employee_and_reuses_workspace(login):
    from ajazz_workbench.api.routes import workbench_auth as auth
    from ajazz_workbench.main import api

    api.dependency_overrides[auth.get_settings]().app_env = "production"
    login.update_roster("unmapped")

    first = login.me(login.token(login.grant())).json()
    assert (first["name"], first["department"]) == ("通讯录员工", "待分配")
    assert first["workspace_id"] == first["id"] != str(login.employee.id)

    second = login.me(login.token(login.grant(state="R" * 43))).json()
    assert second == first


def test_failed_commit_does_not_issue_grant_or_persist_employee(login, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    async def fail(_session):
        raise SQLAlchemyError("sensitive storage detail")

    monkeypatch.setattr(AsyncRosterSession, "commit", fail)
    login.update_roster("unmapped")
    state = login.authorize()
    before = login.redis.writes
    assert desktop_redirect(login.callback(state))["error"] == ["service_unavailable"]
    assert login.redis.writes == before
    assert login.roster.query(Employee).filter_by(name="通讯录员工").count() == 0
    assert login.roster.query(Department).filter_by(name="待分配").count() == 0


@pytest.mark.parametrize("change", ["disabled", "suspended"])
def test_callback_denies_non_active_roster(login, change):
    from ajazz_workbench.api.routes import workbench_auth as auth
    from ajazz_workbench.main import api

    api.dependency_overrides[auth.get_settings]().app_env = "production"
    state = login.authorize()
    login.update_roster(change)
    before = login.redis.writes
    assert desktop_redirect(login.callback(state)) == {
        "state": [DESKTOP_STATE],
        "error": ["access_denied"],
    }
    assert login.redis.writes == before  # Neither an exchange code nor a session was minted.


def test_binding_at_callback_uses_current_employee(login):
    state = login.authorize()
    login.update_roster("rebound")  # No employee was bound at /authorize.
    profile = login.me(login.token(login.grant(state)))
    assert profile.status_code == 200 and profile.json()["id"] == str(login.substitute.id)


@pytest.mark.parametrize("change", ["unmapped", "unverified", "disabled", "suspended", "rebound"])
def test_exchange_rechecks_employee_before_issuing_session(login, change):
    grant = login.grant()
    login.update_roster(change)
    before = login.redis.writes
    response = login.client.post(EXCHANGE, json=grant)
    assert response.status_code == 400
    assert login.redis.writes == before


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ("unmapped", 401),
        ("unverified", 401),
        ("disabled", 403),
        ("suspended", 403),
        ("rebound", 401),
    ],
)
def test_me_rechecks_original_identity_and_employee(login, change, status):
    token = login.token(login.grant())
    login.update_roster(change)
    assert login.me(token).status_code == status
    response = login.client.post("/api/workbench/auth/heartbeat",
                                 headers={"Authorization": f"Bearer {token}"},
                                 json={"inference_token": None})
    assert response.status_code == status


@pytest.mark.parametrize("header", [None, "Basic offline", "Bearer not-issued", "Bearer"])
def test_me_requires_valid_bearer(login, header):
    headers = {} if header is None else {"Authorization": header}
    assert login.client.get(ME, headers=headers).status_code == 401


@pytest.mark.parametrize("failure", ["provider_denied", "provider_unavailable", "oauth_error"])
def test_provider_errors_never_reach_browser_or_exchange_tickets(login, monkeypatch, failure):
    from ajazz_workbench.dingtalk import ProviderDenied, ProviderUnavailable

    login.update_roster("unmapped")
    state = login.authorize()
    marker = "upstream-sensitive-fixture"
    if failure == "oauth_error":
        response = login.client.get(CALLBACK, params={"state": state, "error": marker})
        expected = "provider_error"
    else:
        denied = failure == "provider_denied"

        async def reject(_code):
            raise (ProviderDenied if denied else ProviderUnavailable)(marker)

        monkeypatch.setattr(login.provider, "employee_identity", reject)
        response = login.callback(state)
        expected = "access_denied" if denied else "service_unavailable"
    assert desktop_redirect(response) == {"state": [DESKTOP_STATE], "error": [expected]}
    assert marker not in response.text + str(response.headers)
    assert login.roster.query(EnterpriseIdentity).filter_by(enterprise_id=CORP).count() == 0
    assert login.roster.query(Employee).filter_by(enterprise_id=CORP).count() == 2
    assert login.callback(state).status_code == 400


def test_unconfigured_authorize_fails_closed(login, monkeypatch):
    from ajazz_workbench.api.routes import workbench_auth as auth
    from ajazz_workbench.main import api

    overrides = api.dependency_overrides
    settings = overrides[auth.get_settings]().model_copy(update={"dingtalk_app_secret": None})
    monkeypatch.setitem(overrides, auth.get_settings, lambda: settings)
    monkeypatch.delitem(overrides, auth.get_provider)  # Exercise actual config validation.
    response = login.client.get(AUTHORIZE, params=BINDING)
    assert response.status_code == 503 and "location" not in response.headers
    assert login.redis.writes == 0
