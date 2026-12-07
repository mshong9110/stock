"""API 키 없이 UI 와 로직을 확인하기 위한 모의 브로커. 수치는 실제 시세가 아닌 예시입니다."""

from __future__ import annotations

import math
import time
from decimal import Decimal

from msa.broker.models import Account, Holding, OrderRequest, PortfolioSnapshot, Quote

# (symbol, name, market, currency, qty, avg_price, base_price)
_FIXTURE = [
    ("005930", "삼성전자", "KR", "KRW", "120", "68500", "71200"),
    ("000660", "SK하이닉스", "KR", "KRW", "15", "182000", "198500"),
    ("069500", "KODEX 200", "KR", "KRW", "80", "36200", "35800"),
    ("AAPL", "애플", "US", "USD", "12", "195.40", "231.10"),
    ("NVDA", "엔비디아", "US", "USD", "20", "118.20", "142.75"),
    ("VOO", "Vanguard S&P 500 ETF", "US", "USD", "6.5", "480.00", "512.30"),
]


def _wiggle(symbol: str) -> Decimal:
    """시간에 따라 ±1% 안에서 움직이는 값 (화면 갱신 확인용)."""
    phase = sum(map(ord, symbol))
    return Decimal(str(1 + 0.01 * math.sin(time.time() / 60 + phase)))


class MockBroker:
    name = "mock"

    async def list_accounts(self) -> list[Account]:
        return [Account(seq=1, type="BROKERAGE")]

    async def get_quotes(self, symbols: list[str]) -> list[Quote]:
        table = {r[0]: r for r in _FIXTURE}
        out = []
        for s in symbols:
            r = table.get(s)
            out.append(
                Quote(
                    symbol=s,
                    last_price=(Decimal(r[6]) * _wiggle(s)).quantize(Decimal("0.01")) if r else None,
                    currency=r[3] if r else None,
                )
            )
        return out

    async def get_portfolio(self) -> PortfolioSnapshot:
        holdings = []
        krw = usd = Decimal(0)
        for sym, name, mkt, cur, qty, avg, base in _FIXTURE:
            q, a = Decimal(qty), Decimal(avg)
            last = (Decimal(base) * _wiggle(sym)).quantize(Decimal("0.01") if cur == "USD" else Decimal("1"))
            mv = q * last
            cost = q * a
            if cur == "KRW":
                krw += cost
            else:
                usd += cost
            holdings.append(
                Holding(
                    symbol=sym, name=name, market=mkt, currency=cur, quantity=q, last_price=last, avg_price=a,
                    market_value=mv, profit_loss=mv - cost, profit_rate=(mv - cost) / cost,
                )
            )
        return PortfolioSnapshot(purchase_krw=krw, purchase_usd=usd, holdings=holdings,
                                 cash={"KRW": Decimal(2400000)})

    async def get_usd_krw(self) -> Decimal:
        return Decimal("1400.00")

    async def place_order(self, order: OrderRequest) -> dict:
        raise NotImplementedError

    async def aclose(self) -> None:
        return None
