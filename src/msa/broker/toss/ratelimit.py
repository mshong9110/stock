"""API 그룹별 초당 호출 한도 (공식 문서 기준, 2026-12 확인).

한도는 예고 없이 바뀔 수 있으므로 응답의 X-RateLimit-* 헤더를 우선하고,
429 를 받으면 Retry-After 만큼 기다린 뒤 재시도합니다.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")

GROUP_LIMITS: dict[str, int] = {
    "AUTH": 5,
    "ACCOUNT": 1,
    "ASSET": 5,
    "STOCK": 5,
    "STOCK_ALL": 1,
    "STOCK_TRADING_TREND": 10,
    "MARKET_INFO": 3,
    "MARKET_DATA": 15,
    "MARKET_DATA_CHART": 20,
    "MARKET_INDICATOR_PRICE": 10,
    "MARKET_INDICATOR_CHART": 5,
    "MARKET_INDICATOR": 10,
    "SECTOR": 5,
    "SECTOR_RANKING": 5,
    "RANKING": 5,
    "ORDER": 10,
    "ORDER_HISTORY": 5,
    "ORDER_INFO": 6,
    "CONDITIONAL_ORDER": 5,
    "CONDITIONAL_ORDER_HISTORY": 10,
}

# 장 시작 직후(09:00~09:10 KST) 축소 한도
OPENING_LIMITS: dict[str, int] = {"ORDER_INFO": 3}

# (method, path 정규식) -> 그룹. 먼저 맞는 항목이 이깁니다.
_ROUTES: list[tuple[str, re.Pattern[str], str]] = [
    (m, re.compile(p), g)
    for m, p, g in [
        ("POST", r"^/oauth2/token$", "AUTH"),
        ("GET", r"^/api/v1/accounts$", "ACCOUNT"),
        ("GET", r"^/api/v1/holdings$", "ASSET"),
        ("GET", r"^/api/v1/transactions$", "ASSET"),
        ("GET", r"^/api/v1/candles$", "MARKET_DATA_CHART"),
        ("GET", r"^/api/v1/(prices|orderbook|trades|price-limits)$", "MARKET_DATA"),
        ("GET", r"^/api/v1/market-indicators/prices$", "MARKET_INDICATOR_PRICE"),
        ("GET", r"^/api/v1/market-indicators/[^/]+/candles$", "MARKET_INDICATOR_CHART"),
        ("GET", r"^/api/v1/market-indicators/", "MARKET_INDICATOR"),
        ("GET", r"^/api/v1/(exchange-rate|market-calendar/.+)$", "MARKET_INFO"),
        ("GET", r"^/api/v1/stocks/all$", "STOCK_ALL"),
        ("GET", r"^/api/v1/stocks/[^/]+/", "STOCK_TRADING_TREND"),
        ("GET", r"^/api/v1/stocks$", "STOCK"),
        ("GET", r"^/api/v1/sectors/rankings$", "SECTOR_RANKING"),
        ("GET", r"^/api/v1/sectors", "SECTOR"),
        ("GET", r"^/api/v1/rankings", "RANKING"),
        ("POST", r"^/api/v1/orders", "ORDER"),
        ("GET", r"^/api/v1/orders", "ORDER_HISTORY"),
        ("GET", r"^/api/v1/(buying-power|sellable-quantity|commissions)$", "ORDER_INFO"),
        ("POST", r"^/api/v1/conditional-orders", "CONDITIONAL_ORDER"),
        ("DELETE", r"^/api/v1/conditional-orders", "CONDITIONAL_ORDER"),
        ("GET", r"^/api/v1/conditional-orders", "CONDITIONAL_ORDER_HISTORY"),
    ]
]


def group_for(method: str, path: str) -> str:
    for m, pat, g in _ROUTES:
        if m == method.upper() and pat.search(path):
            return g
    return "DEFAULT"


def _limit_for(group: str, now: datetime | None = None) -> int:
    now = now or datetime.now(KST)
    if group in OPENING_LIMITS and dtime(9, 0) <= now.astimezone(KST).time() < dtime(9, 10):
        return OPENING_LIMITS[group]
    return GROUP_LIMITS.get(group, 1)


class RateLimiter:
    """그룹별 슬라이딩 윈도(1초) 리미터. 한 프로세스 안에서 공유합니다."""

    def __init__(self, safety: float = 1.0, clock=time.monotonic, sleep=asyncio.sleep, limits: dict[str, int] | None = None):
        self._limits = limits  # 지정하면 토스 표 대신 이 한도 사용 (다른 거래소용)
        self._calls: dict[str, list[float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._safety = safety
        self._clock = clock
        self._sleep = sleep

    async def acquire(self, group: str) -> None:
        lock = self._locks.setdefault(group, asyncio.Lock())
        async with lock:
            base = self._limits.get(group, 1) if self._limits is not None else _limit_for(group)
            limit = max(1, int(base * self._safety))
            while True:
                now = self._clock()
                window = [t for t in self._calls.get(group, []) if now - t < 1.0]
                if len(window) < limit:
                    window.append(now)
                    self._calls[group] = window
                    return
                await self._sleep(1.0 - (now - window[0]) + 0.01)
