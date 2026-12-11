from dataclasses import dataclass, field
import os
import re
from urllib.parse import urlsplit


def identity(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 256 or not value.isprintable() or value.strip() != value:
        raise ValueError("invalid identity")
    return value


@dataclass(frozen=True)
class Settings:
    origin: str
    app_id: str
    app_secret: str = field(repr=False)
    corp_id: str

    def __post_init__(self):
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", self.origin):
            raise ValueError("PUBLIC_ORIGIN must be an HTTPS origin without a path")
        if urlsplit(self.origin).port == 0:
            raise ValueError("invalid PUBLIC_ORIGIN port")
        for value in (self.app_id, self.app_secret, self.corp_id):
            identity(value)

    @property
    def callback(self) -> str:
        return self.origin + "/auth/callback"

    @classmethod
    def from_env(cls):
        return cls(*(os.environ[key] for key in ("PUBLIC_ORIGIN", "DINGTALK_APP_ID", "DINGTALK_APP_SECRET", "DINGTALK_CORP_ID")))
