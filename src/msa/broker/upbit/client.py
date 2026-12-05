"""업비트 Open API 클라이언트 (조회 전용).

인증: access_key/nonce(/query_hash) 를 담은 JWT(HS256)를 secret key 로 서명해 Authorization: Bearer 로 전송.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from typing import Any
from urllib.parse import urlencode

import httpx

from msa.broker.toss.ratelimit import RateLimiter

BASE_URL = "https://api.upbit.com"
# 업비트 공개 한도보다 보수적으로 설정 (시세 10/s, 거래소 API 30/s)
LIMITS = {"QUOTATION": 8, "EXCHANGE": 8}


class UpbitApiError(Exception):
    def __init__(self, status: int, name: str, message: str = ""):
        self.status, self.name, self.message = status, name, message
        super().__init__(f"[{status} {name}] {message}")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def make_jwt(access_key: str, secret_key: str, query: dict | None = None, nonce: str | None = None) -> str:
    payload: dict[str, Any] = {"access_key": access_key, "nonce": nonce or str(uuid.uuid4())}
    if query:
        qs = urlencode(query, doseq=True).replace("%5B%5D=", "[]=")  # 업비트는 비인코딩 쿼리 문자열로 해시
        payload["query_hash"] = hashlib.sha512(qs.encode()).hexdigest()
        payload["query_hash_alg"] = "SHA512"
    header = {"alg": "HS256", "typ": "JWT"}
    signing = f"{_b64(json.dumps(header, separators=(',', ':')).encode())}.{_b64(json.dumps(payload, separators=(',', ':')).encode())}"
    sig = hmac.new(secret_key.encode(), signing.encode(), hashlib.sha256).digest()
    return f"{signing}.{_b64(sig)}"


class UpbitClient:
    def __init__(self, access_key: str, secret_key: str, http: httpx.AsyncClient | None = None, limiter: RateLimiter | None = None):
        self._ak = access_key
        self._sk = secret_key
        self._http = http or httpx.AsyncClient(base_url=BASE_URL, timeout=10.0)
        self._limiter = limiter or RateLimiter(limits=LIMITS)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict | None = None, auth: bool = False) -> Any:
        headers = {"Accept": "application/json"}
        if auth:
            headers["Authorization"] = f"Bearer {make_jwt(self._ak, self._sk, params)}"
        await self._limiter.acquire("EXCHANGE" if auth else "QUOTATION")
        r = await self._http.get(path, params=params, headers=headers)
        if r.status_code >= 400:
            try:
                e = r.json().get("error", {})
            except ValueError:
                e = {}
            raise UpbitApiError(r.status_code, e.get("name", "unknown"), e.get("message", r.text[:200]))
        return r.json()

    async def get_accounts(self) -> list[dict]:
        """보유 자산: currency, balance, locked, avg_buy_price, unit_currency"""
        return await self._get("/v1/accounts", auth=True)

    async def get_markets(self) -> list[dict]:
        return await self._get("/v1/market/all")

    async def get_tickers(self, markets: list[str]) -> list[dict]:
        out: list[dict] = []
        for i in range(0, len(markets), 100):
            out += await self._get("/v1/ticker", params={"markets": ",".join(markets[i : i + 100])})
        return out
