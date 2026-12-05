"""웹 UI 에서 입력한 연동 설정을 로컬 파일(var/settings.json, 권한 600)에 저장합니다.

- 화면에는 비밀 값을 돌려주지 않고 '저장됨' 여부와 끝 4자리만 보여줍니다.
- 파일 값이 .env 값보다 우선합니다.
- 실주문 스위치(MSA_TRADING_ENABLED)는 안전을 위해 화면에서 바꿀 수 없고 .env 에서만 켭니다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr

from msa.config import Settings

SECRET_FIELDS = {"toss_client_secret", "upbit_secret_key", "solapi_api_secret", "smsgate_password"}
FIELDS = ["toss_client_id", "toss_client_secret", "toss_account_seq", "upbit_access_key", "upbit_secret_key",
          "usd_krw_fallback", "mock", "notify_phone", "solapi_api_key", "solapi_api_secret", "solapi_sender",
          "smsgate_url", "smsgate_user", "smsgate_password", "sms_provider", "approval_ttl_min"]
PHONE_FIELDS = {"notify_phone", "solapi_sender"}


class SettingsUpdate(BaseModel):
    """None = 그대로 두기, "" = 지우기."""

    toss_client_id: str | None = Field(default=None, max_length=200)
    toss_client_secret: str | None = Field(default=None, max_length=500)
    toss_account_seq: str | None = Field(default=None, max_length=30)
    upbit_access_key: str | None = Field(default=None, max_length=200)
    upbit_secret_key: str | None = Field(default=None, max_length=500)
    usd_krw_fallback: str | None = Field(default=None, max_length=30)
    mock: bool | None = None
    notify_phone: str | None = Field(default=None, max_length=20)
    solapi_api_key: str | None = Field(default=None, max_length=100)
    solapi_api_secret: str | None = Field(default=None, max_length=200)
    solapi_sender: str | None = Field(default=None, max_length=20)
    smsgate_url: str | None = Field(default=None, max_length=200)
    smsgate_user: str | None = Field(default=None, max_length=100)
    smsgate_password: str | None = Field(default=None, max_length=200)
    sms_provider: str | None = Field(default=None, max_length=20)
    approval_ttl_min: str | None = Field(default=None, max_length=5)


def _mask(v: str) -> str:
    return ("•" * 6 + v[-4:]) if len(v) > 8 else "•" * len(v)


class SettingsStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def save(self, upd: SettingsUpdate) -> dict:
        data = self.load()
        for k, v in upd.model_dump(exclude_none=True).items():
            if isinstance(v, str):
                v = v.strip()
                if k == "toss_account_seq" and v and not v.isdigit():
                    raise ValueError("계좌 번호(accountSeq)는 숫자여야 합니다.")
                if k == "usd_krw_fallback" and v:
                    float(v.replace(",", ""))
                    v = v.replace(",", "")
                if k in PHONE_FIELDS and v:
                    v = v.replace("-", "").replace(" ", "")
                    if not (v.isdigit() and 8 <= len(v) <= 12):
                        raise ValueError("전화번호는 숫자만 입력하세요 (예: 01012345678).")
                if k == "sms_provider" and v not in ("", "smsgate", "solapi"):
                    raise ValueError("문자 발송 수단은 smsgate 또는 solapi 중 하나입니다.")
                if k == "smsgate_url" and v:
                    v = v.rstrip("/")
                    if not v.startswith(("http://", "https://")):
                        v = "http://" + v
                if k == "approval_ttl_min" and v and not (v.isdigit() and 1 <= int(v) <= 60):
                    raise ValueError("승인 유효시간은 1~60분 사이로 입력하세요.")
                if v == "":
                    data.pop(k, None)
                    continue
            data[k] = v
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        return data

    def merged(self, base: Settings) -> Settings:
        """.env 기반 설정에 파일 값을 덮어쓴 사본."""
        data = self.load()
        upd: dict = {}
        for k in FIELDS:
            if k not in data:
                continue
            v = data[k]
            if k in SECRET_FIELDS:
                v = SecretStr(v)
            elif k in ("toss_account_seq", "approval_ttl_min"):
                v = int(v)
            elif k == "usd_krw_fallback":
                v = float(v)
            upd[k] = v
        return base.model_copy(update=upd)

    def public_view(self, s: Settings) -> dict:
        """화면용: 비밀 값은 가리고 출처(파일/.env)를 표시."""
        data = self.load()

        def item(k: str, value: str):
            src = "ui" if k in data else ("env" if value else None)
            shown = _mask(value) if (k in SECRET_FIELDS and value) else value
            return {"value": shown, "set": bool(value), "source": src}

        return {
            "toss_client_id": item("toss_client_id", s.toss_client_id),
            "toss_client_secret": item("toss_client_secret", s.toss_client_secret.get_secret_value()),
            "toss_account_seq": item("toss_account_seq", str(s.toss_account_seq or "")),
            "upbit_access_key": item("upbit_access_key", s.upbit_access_key),
            "upbit_secret_key": item("upbit_secret_key", s.upbit_secret_key.get_secret_value()),
            "usd_krw_fallback": item("usd_krw_fallback", str(s.usd_krw_fallback or "")),
            "notify_phone": item("notify_phone", s.notify_phone),
            "solapi_api_key": item("solapi_api_key", s.solapi_api_key),
            "solapi_api_secret": item("solapi_api_secret", s.solapi_api_secret.get_secret_value()),
            "solapi_sender": item("solapi_sender", s.solapi_sender),
            "smsgate_url": item("smsgate_url", s.smsgate_url),
            "smsgate_user": item("smsgate_user", s.smsgate_user),
            "smsgate_password": item("smsgate_password", s.smsgate_password.get_secret_value()),
            "sms_provider": s.sms_provider,
            "approval_ttl_min": s.approval_ttl_min,
            "sms_enabled": s.sms_enabled,
            "sms_reply_enabled": s.sms_reply_enabled,
            "mock": s.mock,
            "trading_enabled": s.trading_enabled,
            "toss_enabled": s.toss_enabled,
            "upbit_enabled": s.upbit_enabled,
            "storage_path": str(self.path.resolve()),
        }
