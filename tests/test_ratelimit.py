from datetime import datetime

from msa.broker.toss.ratelimit import KST, RateLimiter, _limit_for, group_for


def test_group_mapping():
    assert group_for("GET", "/api/v1/prices") == "MARKET_DATA"
    assert group_for("GET", "/api/v1/candles") == "MARKET_DATA_CHART"
    assert group_for("POST", "/api/v1/orders") == "ORDER"
    assert group_for("POST", "/api/v1/orders/123/cancel") == "ORDER"
    assert group_for("GET", "/api/v1/orders/123") == "ORDER_HISTORY"
    assert group_for("GET", "/api/v1/stocks/005930/short-selling") == "STOCK_TRADING_TREND"
    assert group_for("GET", "/api/v1/stocks/all") == "STOCK_ALL"
    assert group_for("GET", "/api/v1/market-calendar/US") == "MARKET_INFO"
    assert group_for("GET", "/api/v1/accounts") == "ACCOUNT"


def test_opening_limit():
    assert _limit_for("ORDER_INFO", datetime(2026, 12, 7, 9, 5, tzinfo=KST)) == 3
    assert _limit_for("ORDER_INFO", datetime(2026, 12, 7, 10, 0, tzinfo=KST)) == 6


async def test_limiter_waits_when_full():
    t = [0.0]
    slept = []

    async def sleep(s):
        slept.append(s)
        t[0] += s

    rl = RateLimiter(clock=lambda: t[0], sleep=sleep)
    for _ in range(2):  # ACCOUNT = 1/s
        await rl.acquire("ACCOUNT")
    assert len(slept) == 1 and slept[0] > 0.9
