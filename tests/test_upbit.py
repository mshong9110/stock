import base64
import hashlib
import hmac
import json
from decimal import Decimal

import httpx
import respx

from msa.assets.models import AssetClass
from msa.broker.toss.ratelimit import RateLimiter
from msa.broker.upbit.client import UpbitClient, make_jwt
from msa.broker.upbit.source import UpbitSource


def _decode(part):
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def test_jwt_hs256_and_query_hash():
    tok = make_jwt("AK", "SK", {"market": "KRW-BTC"}, nonce="n1")
    h, p, s = tok.split(".")
    assert _decode(h) == {"alg": "HS256", "typ": "JWT"}
    pl = _decode(p)
    assert pl["access_key"] == "AK" and pl["nonce"] == "n1" and pl["query_hash_alg"] == "SHA512"
    assert pl["query_hash"] == hashlib.sha512(b"market=KRW-BTC").hexdigest()
    sig = base64.urlsafe_b64encode(hmac.new(b"SK", f"{h}.{p}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    assert s == sig
    assert "query_hash" not in _decode(make_jwt("AK", "SK").split(".")[1])


async def _nosleep(_):
    return None


async def test_upbit_positions():
    with respx.mock(base_url="https://api.upbit.com") as m:
        acc = m.get("/v1/accounts").mock(return_value=httpx.Response(200, json=[
            {"currency": "KRW", "balance": "100000.5", "locked": "0", "avg_buy_price": "0", "unit_currency": "KRW"},
            {"currency": "BTC", "balance": "0.01", "locked": "0.002", "avg_buy_price": "90000000", "unit_currency": "KRW"},
            {"currency": "APENFT", "balance": "3", "locked": "0", "avg_buy_price": "0", "unit_currency": "KRW"},
            {"currency": "ETH", "balance": "0", "locked": "0", "avg_buy_price": "0", "unit_currency": "KRW"},
        ]))
        m.get("/v1/market/all").mock(return_value=httpx.Response(200, json=[{"market": "KRW-BTC"}, {"market": "KRW-ETH"}]))
        tk = m.get("/v1/ticker").mock(return_value=httpx.Response(200, json=[{"market": "KRW-BTC", "trade_price": 100000000}]))
        c = UpbitClient("AK", "SK", http=httpx.AsyncClient(base_url="https://api.upbit.com"),
                        limiter=RateLimiter(limits={"QUOTATION": 8, "EXCHANGE": 8}, sleep=_nosleep))
        ps = await UpbitSource(c).positions()
        assert acc.calls[0].request.headers["Authorization"].startswith("Bearer ")
        assert tk.calls[0].request.url.params["markets"] == "KRW-BTC"
    by = {p.symbol: p for p in ps}
    assert set(by) == {"KRW", "BTC", "APENFT"}  # 잔고 0 인 ETH 제외
    assert by["KRW"].asset_class == AssetClass.CASH and by["KRW"].value == Decimal("100000.5")
    btc = by["BTC"]
    assert btc.quantity == Decimal("0.012") and btc.value == Decimal("1200000.000") and btc.cost == Decimal("1080000.000")
    assert by["APENFT"].value == 0 and by["APENFT"].note == "원화 시세 없음"
