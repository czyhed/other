import json
from urllib.parse import urlencode

import httpx

from .config import identity

AUTHORIZE = 'https://login.dingtalk.com/oauth2/auth'
TOKEN = 'https://api.dingtalk.com/v1.0/oauth2/userAccessToken'
CONTACT = 'https://api.dingtalk.com/v1.0/contact/users/me'


class UpstreamFailure(Exception):
    pass


class TenantDenied(Exception):
    pass


class DingTalk:
    def __init__(self, settings, client):
        self.settings = settings
        self.client = client

    def login_url(self, state):
        return AUTHORIZE + '?' + urlencode(dict(redirect_uri=self.settings.callback,
            response_type='code', client_id=self.settings.app_id, scope='openid corpid',
            prompt='consent', corpId=self.settings.corp_id, state=state))

    def _request(self, method, url, headers=None, **kwargs):
        headers = {'Accept-Encoding': 'identity', **(headers or {})}
        try:
            with self.client.stream(method, url, headers=headers, follow_redirects=False, **kwargs) as response:
                if response.status_code != 200 or response.headers.get('content-encoding', 'identity').lower() != 'identity':
                    raise UpstreamFailure()
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    if len(data) + len(chunk) > 65536:
                        raise UpstreamFailure()
                    data.extend(chunk)
            body = json.loads(data)
            if not isinstance(body, dict):
                raise UpstreamFailure()
            return body
        except (httpx.HTTPError, ValueError, RecursionError):
            raise UpstreamFailure() from None

    def verified_union_id(self, code):
        body = self._request('POST', TOKEN, json=dict(clientId=self.settings.app_id,
            clientSecret=self.settings.app_secret, code=code, grantType='authorization_code'))
        if body.get('corpId') != self.settings.corp_id:
            raise TenantDenied()
        token = body.get('accessToken')
        if not isinstance(token, str) or not 1 <= len(token) <= 4096 or not all('!' <= c <= '~' for c in token):
            raise UpstreamFailure()
        profile = self._request('GET', CONTACT, headers={'x-acs-dingtalk-access-token': token})
        try:
            return identity(profile.get('unionId'))
        except ValueError:
            raise UpstreamFailure() from None
