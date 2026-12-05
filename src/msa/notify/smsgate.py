"""안드로이드 문자 중계 폰: 'SMS Gateway for Android' 앱(오픈소스, https://sms-gate.app)의 로컬 서버 모드.

- 중계 폰(별도 유심)이 내 휴대폰으로 문자를 보내고, 내가 보낸 답장을 받아 둡니다.
- PC 가 같은 와이파이에서 중계 폰의 받은 문자함(GET /inbox)을 몇 초마다 확인합니다.
  PC 를 인터넷에 공개하거나 포트를 열 필요가 없습니다.
- 인증: 앱 홈 화면에 나오는 사용자 이름·비밀번호 (HTTP Basic).
"""

from __future__ import annotations

from datetime import datetime

import httpx
from pydantic import BaseModel


class SmsGateError(RuntimeError):
    pass


class InboundSms(BaseModel):
    id: str
    sender: str
    text: str
    received_at: datetime | None = None


class SmsGate:
    def __init__(self, base_url: str, user: str, password: str, http: httpx.AsyncClient | None = None):
        self.base = base_url.rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=10)
        self._auth = httpx.BasicAuth(user, password)

    async def _req(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            r = await self._http.request(method, self.base + path, auth=self._auth, **kw)
        except httpx.HTTPError as e:
            raise SmsGateError(f"중계 폰에 연결할 수 없습니다 ({type(e).__name__}). 같은 와이파이인지, 앱의 로컬 서버가 켜져 있는지 확인하세요.") from None
        if r.status_code == 401:
            raise SmsGateError("중계 폰 앱의 사용자 이름 또는 비밀번호가 맞지 않습니다.")
        if r.status_code >= 400:
            raise SmsGateError(f"중계 폰 오류 {r.status_code}: {r.text[:200]}")
        return r

    async def health(self) -> dict:
        return (await self._req("GET", "/health")).json()

    async def send(self, to: str, text: str) -> dict:
        body = {"textMessage": {"text": text}, "phoneNumbers": [to]}
        return (await self._req("POST", "/message", json=body)).json()

    async def inbox(self, limit: int = 30) -> list[InboundSms]:
        r = await self._req("GET", "/inbox", params={"limit": limit})
        out = []
        for m in r.json():
            if str(m.get("type", "SMS")).upper() not in ("SMS", "TEXT"):
                continue
            out.append(InboundSms(id=str(m["id"]), sender=str(m.get("sender") or ""),
                                  text=str(m.get("contentPreview") or m.get("text") or m.get("message") or ""),
                                  received_at=m.get("createdAt") or m.get("receivedAt")))
        return out

    async def aclose(self) -> None:
        await self._http.aclose()
