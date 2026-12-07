"""자산 출처(Source). 각 출처는 Position 목록을 돌려줍니다.

- TossSource: 토스증권 보유 주식 (국내/미국) + 현금 주문 가능 금액
- UpbitSource: 업비트 코인 + 원화 예수금
- ManualSource: 직접 입력한 부동산·현금·기타 자산 (SQLite)
"""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol

from msa.assets.models import AssetClass, Position
from msa.broker.base import BrokerAdapter


class AssetSource(Protocol):
    name: str
    label: str

    async def positions(self) -> list[Position]: ...


class StockBrokerSource:
    """주식 브로커(토스증권 또는 모의) 보유 종목을 Position 으로 변환."""

    label = "토스증권"

    def __init__(self, broker: BrokerAdapter, name: str = "toss"):
        self.broker = broker
        self.name = name

    async def positions(self) -> list[Position]:
        snap = await self.broker.get_portfolio()
        out = []
        for h in snap.holdings:
            cur = (h.currency or ("USD" if h.market == "US" else "KRW")).upper()
            value = h.market_value if h.market_value is not None else h.quantity * (h.last_price or Decimal(0))
            out.append(
                Position(
                    source=self.name,
                    asset_class=AssetClass.STOCK_US if cur == "USD" or h.market == "US" else AssetClass.STOCK_KR,
                    symbol=h.symbol,
                    name=h.name,
                    currency=cur,
                    quantity=h.quantity,
                    avg_price=h.avg_price,
                    last_price=h.last_price,
                    value=value,
                    cost=h.quantity * h.avg_price if h.avg_price is not None else None,
                )
            )
        for cur, amt in snap.cash.items():
            out.append(
                Position(
                    source=self.name,
                    asset_class=AssetClass.CASH,
                    symbol=cur,
                    name=f"{self.label} {'원화' if cur == 'KRW' else '달러'}",
                    currency=cur,
                    value=amt,
                    cost=amt,
                )
            )
        return out
