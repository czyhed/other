"""Resolve a DingTalk login to a roster unionId after verifying enterprise membership."""

import asyncio
import json
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode

from httpx import AsyncClient, HTTPError


class ProviderDenied(Exception):
    """The authorization or enterprise membership check failed."""


class ProviderUnavailable(Exception):
    """DingTalk could not supply a usable response."""


_API = "https://api.dingtalk.com"
_USER_TOKEN = "/v1.0/oauth2/userAccessToken"
_MAX_BODY = 65536
_TIMEOUT = 5.0


def _object(data: bytes | bytearray) -> dict:
    if len(data) > _MAX_BODY:
        raise ProviderUnavailable()
    try:
        body = json.loads(data)
    except (ValueError, RecursionError):
        raise ProviderUnavailable() from None
    if not isinstance(body, dict):
        raise ProviderUnavailable()
    return body


def _opaque(value: object) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 4096
        or not all("!" <= char <= "~" for char in value)
    ):
        raise ProviderUnavailable()
    return value


async def _request(client: AsyncClient, method: str, path: str, **kwargs) -> dict:
    try:
        async with client.stream(method, _API + path, **kwargs) as response:
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ProviderUnavailable()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > _MAX_BODY:
                    raise ProviderUnavailable()
                data.extend(chunk)
            body = _object(data)
            if response.status_code == 200:
                return body
            if (
                path == _USER_TOKEN
                and response.status_code in (400, 401, 403)
                and body.get("code")
                in (
                    "invalidGrant",
                    "invalid_grant",
                    "invalidParameter.authCode",
                    "invalidParameter.code",
                )
            ):
                raise ProviderDenied()
            raise ProviderUnavailable()
    except HTTPError:
        raise ProviderUnavailable() from None


@dataclass(frozen=True)
class VerifiedEmployee:
    enterprise_id: str
    stable_user_id: str
    name: str


def _directory_request(app_token: str, path: str, payload: dict[str, str]) -> dict:
    # This legacy endpoint requires a token in the query. httpx logs request URLs at INFO.
    # Use a direct TLS connection here, with wire debugging off and no redirect handling.
    query = urlencode({"access_token": app_token})
    try:
        with closing(HTTPSConnection("oapi.dingtalk.com", timeout=_TIMEOUT)) as connection:
            connection.set_debuglevel(0)
            connection.request(
                "POST",
                f"{path}?{query}",
                body=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json", "Accept-Encoding": "identity"},
            )
            with connection.getresponse() as response:
                if (
                    response.status != 200
                    or response.getheader("Content-Encoding", "identity").lower() != "identity"
                ):
                    raise ProviderUnavailable()
                body = _object(response.read(_MAX_BODY + 1))
    except (OSError, HTTPException):
        raise ProviderUnavailable() from None

    errcode = body.get("errcode")
    if type(errcode) is not int:
        raise ProviderUnavailable()
    if errcode == 60121:  # The unionid does not resolve to a directory user.
        raise ProviderDenied()
    if errcode != 0 or not isinstance(result := body.get("result"), dict):
        raise ProviderUnavailable()
    return result


def _internal_employee_name(app_token: str, union_id: str) -> str:
    result = _directory_request(app_token, "/topapi/user/getbyunionid", {"unionid": union_id})
    contact_type = result.get("contact_type")
    if type(contact_type) is not int or contact_type not in (0, 1):
        raise ProviderUnavailable()
    if contact_type == 1:  # External contact.
        raise ProviderDenied()
    user_id = _opaque(result.get("userid"))
    detail = _directory_request(app_token, "/topapi/v2/user/get", {"userid": user_id})
    if _opaque(detail.get("userid")) != user_id or _opaque(detail.get("unionid")) != union_id:
        raise ProviderDenied()
    if type(detail.get("active")) is not bool:
        raise ProviderUnavailable()
    if not detail["active"]:
        raise ProviderDenied()
    # Use the enterprise directory name, never a self-selected OAuth nickname or an ID.
    name = detail.get("name")
    if not isinstance(name, str) or len(name) > 128 or not name.isprintable() or not name.strip():
        raise ProviderUnavailable()
    return name.strip()


class DingTalkProvider:
    def __init__(self, app_key: str, app_secret: str, corp_id: str, callback_url: str):
        if not all((app_key, app_secret, corp_id, callback_url)):
            raise ValueError("Incomplete DingTalk application configuration")
        self._app_key = app_key
        self._app_secret = app_secret
        self._corp_id = corp_id
        self._callback_url = callback_url

    def authorization_url(self, state: str) -> str:
        query = urlencode(
            {
                "redirect_uri": self._callback_url,
                "response_type": "code",
                "client_id": self._app_key,
                "scope": "openid corpid",
                "prompt": "consent",
                "corpId": self._corp_id,
                "state": state,
            }
        )
        return "https://login.dingtalk.com/oauth2/auth?" + query

    def _client(self) -> AsyncClient:
        return AsyncClient(
            timeout=_TIMEOUT,
            follow_redirects=False,
            trust_env=False,
            headers={"Accept-Encoding": "identity"},
        )

    async def _directory_name(self, client: AsyncClient, union_id: str) -> str:
        app = await _request(
            client,
            "POST",
            "/v1.0/oauth2/accessToken",
            json={"appKey": self._app_key, "appSecret": self._app_secret},
        )
        return await asyncio.to_thread(
            _internal_employee_name, _opaque(app.get("accessToken")), union_id
        )

    async def employee_identity(self, code: str) -> VerifiedEmployee:
        async with self._client() as client:
            grant = await _request(
                client,
                "POST",
                _USER_TOKEN,
                json={
                    "clientId": self._app_key,
                    "clientSecret": self._app_secret,
                    "grantType": "authorization_code",
                    "code": code,
                },
            )
            if grant.get("corpId") != self._corp_id:
                raise ProviderDenied()
            profile = await _request(
                client,
                "GET",
                "/v1.0/contact/users/me",
                headers={
                    "x-acs-dingtalk-access-token": _opaque(grant.get("accessToken")),
                },
            )
            union_id = _opaque(profile.get("unionId"))
            if len(union_id) > 256:
                raise ProviderUnavailable()
            name = await self._directory_name(client, union_id)
        return VerifiedEmployee(self._corp_id, union_id, name)
