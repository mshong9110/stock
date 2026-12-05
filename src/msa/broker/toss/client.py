"""토스증권 Open API 저수준 HTTP 클라이언트."""

from __future__ import annotations

import asyncio
import logging
import random
from pathlib import Path
from typing import Any

import httpx

from msa.broker.toss.errors import TOKEN_ERROR_CODES, TossApiError
from msa.broker.toss.ratelimit import RateLimiter, group_for
from msa.broker.toss.token import TokenManager

log = logging.getLogger(__name__)

MAX_RETRIES = 3


class TossClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        token_cache_path: Path,
        base_url: str = "https://openapi.tossinvest.com",
        account_seq: int | None = None,
        http: httpx.AsyncClient | None = None,
        limiter: RateLimiter | None = None,
        sleep=asyncio.sleep,
    ):
        self._client_id = client_id
        self._client_secret = client_secret
        self.account_seq = account_seq
        self._http = http or httpx.AsyncClient(base_url=base_url, timeout=10.0)
        self._limiter = limiter or RateLimiter()
        self._sleep = sleep
        self.tokens = TokenManager(token_cache_path, self._issue_token)

    async def aclose(self) -> None:
        await self._http.aclose()

    # ---- 인증 -------------------------------------------------------------
    async def _issue_token(self) -> tuple[str, int]:
        await self._limiter.acquire("AUTH")
        r = await self._http.post(
            "/oauth2/token",
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            },
            headers={"Accept": "application/json"},
        )
        if r.status_code != 200:
            body = _safe_json(r)
            code = body.get("error") if isinstance(body.get("error"), str) else "token-issue-failed"
            raise TossApiError(r.status_code, code, body.get("error_description", r.text[:200]))
        d = r.json()
        log.info("토스증권 액세스 토큰 발급 (expires_in=%s)", d.get("expires_in"))
        return d["access_token"], int(d.get("expires_in") or 3600)

    # ---- 공통 요청 ---------------------------------------------------------
    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        account: bool = False,
    ) -> Any:
        """요청을 보내고 응답의 result 를 돌려줍니다.

        - GET 은 429/5xx/네트워크 오류에 지수 백오프로 재시도
        - POST/DELETE 는 중복 주문 위험 때문에 429(처리 전 거절)와 토큰 오류만 재시도
        """
        method = method.upper()
        group = group_for(method, path)
        idempotent = method == "GET"
        token_refreshed = False
        attempt = 0

        while True:
            token = await self.tokens.get()
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if account:
                if self.account_seq is None:
                    raise RuntimeError("계좌(accountSeq)가 설정되지 않았습니다.")
                headers["X-Tossinvest-Account"] = str(self.account_seq)

            await self._limiter.acquire(group)
            try:
                r = await self._http.request(method, path, params=_clean(params), json=json, headers=headers)
            except httpx.TransportError as e:
                if idempotent and attempt < MAX_RETRIES:
                    attempt += 1
                    await self._sleep(_backoff(attempt))
                    continue
                raise TossApiError(0, "network-error", str(e)) from e

            if r.status_code < 400:
                body = r.json() if r.content else {}
                return body.get("result", body) if isinstance(body, dict) else body

            err = _to_error(r)

            if r.status_code == 401 and err.code in TOKEN_ERROR_CODES and not token_refreshed:
                token_refreshed = True
                await self.tokens.invalidate_and_refresh(stale=token)
                continue

            if r.status_code == 429 and attempt < MAX_RETRIES:
                attempt += 1
                wait = _retry_after(r, err) or _backoff(attempt)
                log.warning("429 rate limited (%s), %.1fs 대기", group, wait)
                await self._sleep(wait)
                continue

            if r.status_code >= 500 and idempotent and attempt < MAX_RETRIES:
                attempt += 1
                await self._sleep(_backoff(attempt))
                continue

            raise err

    # ---- 엔드포인트 --------------------------------------------------------
    async def get_accounts(self) -> list[dict]:
        return await self.request("GET", "/api/v1/accounts")

    async def get_holdings(self, symbol: str | None = None) -> dict:
        return await self.request("GET", "/api/v1/holdings", params={"symbol": symbol}, account=True)

    async def get_prices(self, symbols: list[str]) -> list[dict]:
        if not 1 <= len(symbols) <= 200:
            raise ValueError("symbols 는 1~200개여야 합니다.")
        return await self.request("GET", "/api/v1/prices", params={"symbols": ",".join(symbols)})

    async def get_candles(self, symbol: str, interval: str = "1d", count: int = 100, before: str | None = None) -> list[dict]:
        return await self.request(
            "GET", "/api/v1/candles", params={"symbol": symbol, "interval": interval, "count": count, "before": before}
        )

    async def get_orderbook(self, symbol: str) -> dict:
        return await self.request("GET", "/api/v1/orderbook", params={"symbol": symbol})

    async def get_exchange_rate(self, base: str = "USD", quote: str = "KRW", date_time: str | None = None) -> dict:
        """rate(매수 환율), midRate(매매기준율), validFrom/validUntil 등을 반환."""
        return await self.request(
            "GET", "/api/v1/exchange-rate", params={"baseCurrency": base, "quoteCurrency": quote, "dateTime": date_time}
        )

    async def get_buying_power(self, **params) -> Any:
        return await self.request("GET", "/api/v1/buying-power", params=params, account=True)

    async def list_orders(self, **params) -> Any:
        return await self.request("GET", "/api/v1/orders", params=params, account=True)

    async def create_order(self, body: dict) -> Any:
        """실주문. 직접 호출하지 말고 BrokerGateway.place_order 를 통해서만 사용합니다."""
        return await self.request("POST", "/api/v1/orders", json=body, account=True)


def _clean(params: dict | None) -> dict | None:
    if params is None:
        return None
    return {k: v for k, v in params.items() if v is not None}


def _safe_json(r: httpx.Response) -> dict:
    try:
        d = r.json()
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _to_error(r: httpx.Response) -> TossApiError:
    e = _safe_json(r).get("error")
    if isinstance(e, dict):
        return TossApiError(r.status_code, e.get("code", "unknown"), e.get("message", ""), e.get("requestId"), e.get("data"))
    return TossApiError(r.status_code, str(e or "unknown"), r.text[:200], r.headers.get("X-Request-Id"))


def _retry_after(r: httpx.Response, err: TossApiError) -> float | None:
    h = r.headers.get("Retry-After")
    if h:
        try:
            return float(h)
        except ValueError:
            pass
    return err.retry_after_seconds


def _backoff(attempt: int) -> float:
    return min(8.0, 0.5 * 2 ** (attempt - 1)) + random.uniform(0, 0.25)
