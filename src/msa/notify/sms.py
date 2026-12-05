"""솔라피(SOLAPI) 문자 발송. 국내 문자 API 는 답장 수신(MO)을 기본 제공하지 않아 알림 전용입니다.

인증: Authorization: HMAC-SHA256 apiKey=..., date=..., salt=..., signature=HMAC_SHA256(secret, date+salt)
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime

import httpx

BASE = "https://api.solapi.com"


class SmsError(RuntimeError):
    pass


def auth_header(api_key: str, api_secret: str, now: datetime | None = None, salt: str | None = None) -> str:
    date = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    salt = salt or secrets.token_hex(16)
    sig = hmac.new(api_secret.encode(), (date + salt).encode(), hashlib.sha256).hexdigest()
    return f"HMAC-SHA256 apiKey={api_key}, date={date}, salt={salt}, signature={sig}"


class SolapiSms:
    def __init__(self, api_key: str, api_secret: str, sender: str, http: httpx.AsyncClient | None = None):
        self.api_key = api_key
        self._secret = api_secret
        self.sender = sender
        self._http = http or httpx.AsyncClient(base_url=BASE, timeout=10)

    async def send(self, to: str, text: str) -> dict:
        body = {"messages": [{"to": to, "from": self.sender, "text": text}]}
        try:
            r = await self._http.post(f"{BASE}/messages/v4/send-many/detail", json=body,
                                      headers={"Authorization": auth_header(self.api_key, self._secret)})
        except httpx.HTTPError as e:
            raise SmsError(f"솔라피 연결 실패: {type(e).__name__}") from None
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            raise SmsError(f"솔라피 오류 {r.status_code}: {data.get('errorCode', '')} {data.get('errorMessage', '')}".strip())
        failed = data.get("failedMessageList") or []
        if failed:
            f = failed[0]
            raise SmsError(f"문자 발송 실패: {f.get('statusCode', '')} {f.get('statusMessage', '')}".strip())
        return data

    async def aclose(self) -> None:
        await self._http.aclose()
