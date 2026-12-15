"""Independent admin OAuth client; test providers replace this adapter through DI."""

from typing import Protocol

from ajazz_workbench.config import Settings
from ajazz_workbench.dingtalk import DingTalkProvider, VerifiedEmployee

CALLBACK = "/api/admin/auth/dingtalk/callback"


class AdminDingTalkProvider(Protocol):
    def authorization_url(self, state: str) -> str: ...

    async def employee_identity(self, code: str) -> VerifiedEmployee: ...


def configured_provider(
    cfg: Settings, origin: str, enterprise: str
) -> AdminDingTalkProvider | None:
    key = cfg.admin_dingtalk_app_key
    secret = cfg.admin_dingtalk_app_secret.get_secret_value()
    callback = cfg.admin_dingtalk_callback_url
    if not (
        key
        and key == key.strip()
        and key != cfg.dingtalk_app_key.strip()
        and secret.strip()
        and callback == origin + CALLBACK
    ):
        return None
    # Reuse DingTalk's verified corporate directory lookup, not its employee login/session flow.
    return DingTalkProvider(key, secret, enterprise, callback)
