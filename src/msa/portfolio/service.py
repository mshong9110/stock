"""포트폴리오 뷰: 국내·미국 보유 종목을 원화로 환산해 합계, 비중, 손익을 계산합니다."""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from msa.gateway import BrokerGateway

KST = ZoneInfo("Asia/Seoul")
ZERO = Decimal(0)


class PositionView(BaseModel):
    symbol: str
    name: str
    market: str
    currency: str
    quantity: Decimal
    avg_price: Decimal | None
    last_price: Decimal | None
    value_local: Decimal
    cost_local: Decimal
    value_krw: Decimal
    cost_krw: Decimal
    pl_krw: Decimal
    pl_rate: Decimal | None
    weight: Decimal  # 0~1


class Bucket(BaseModel):
    key: str
    value_krw: Decimal
    cost_krw: Decimal
    pl_krw: Decimal
    pl_rate: Decimal | None
    weight: Decimal


class PortfolioView(BaseModel):
    as_of: datetime
    usd_krw: Decimal
    total_value_krw: Decimal
    total_cost_krw: Decimal
    total_pl_krw: Decimal
    total_pl_rate: Decimal | None
    by_market: list[Bucket]
    positions: list[PositionView]
    source: str


def _r(v: Decimal, q: str = "1") -> Decimal:
    return v.quantize(Decimal(q), rounding=ROUND_HALF_UP)


def _rate(pl: Decimal, cost: Decimal) -> Decimal | None:
    return _r(pl / cost, "0.0001") if cost else None


class PortfolioService:
    def __init__(self, gateway: BrokerGateway):
        self.gw = gateway

    async def build(self) -> PortfolioView:
        snap = await self.gw.get_portfolio()
        fx = await self.gw.get_usd_krw() if any(h.currency == "USD" for h in snap.holdings) else Decimal(0)

        rows = []
        for h in snap.holdings:
            cur = (h.currency or ("USD" if h.market == "US" else "KRW")).upper()
            mult = fx if cur == "USD" else Decimal(1)
            value_local = h.market_value if h.market_value is not None else h.quantity * (h.last_price or ZERO)
            cost_local = h.quantity * (h.avg_price or ZERO)
            # 미국 종목의 원화 원가는 현재 환율로 환산한 근사치입니다 (매수 시점 환율 아님).
            rows.append((h, cur, value_local, cost_local, value_local * mult, cost_local * mult))

        total_value = sum((r[4] for r in rows), ZERO)
        total_cost = sum((r[5] for r in rows), ZERO)

        positions = [
            PositionView(
                symbol=h.symbol,
                name=h.name,
                market=(h.market or ("US" if cur == "USD" else "KR")),
                currency=cur,
                quantity=h.quantity,
                avg_price=h.avg_price,
                last_price=h.last_price,
                value_local=_r(vl, "0.01"),
                cost_local=_r(cl, "0.01"),
                value_krw=_r(vk),
                cost_krw=_r(ck),
                pl_krw=_r(vk - ck),
                pl_rate=_rate(vk - ck, ck),
                weight=_r(vk / total_value, "0.0001") if total_value else ZERO,
            )
            for h, cur, vl, cl, vk, ck in rows
        ]
        positions.sort(key=lambda p: p.value_krw, reverse=True)

        buckets = []
        for mkt in ("KR", "US"):
            ps = [p for p in positions if p.market == mkt]
            if not ps:
                continue
            v = sum((p.value_krw for p in ps), ZERO)
            c = sum((p.cost_krw for p in ps), ZERO)
            buckets.append(
                Bucket(key=mkt, value_krw=v, cost_krw=c, pl_krw=v - c, pl_rate=_rate(v - c, c),
                       weight=_r(v / total_value, "0.0001") if total_value else ZERO)
            )

        return PortfolioView(
            as_of=datetime.now(KST),
            usd_krw=fx,
            total_value_krw=_r(total_value),
            total_cost_krw=_r(total_cost),
            total_pl_krw=_r(total_value - total_cost),
            total_pl_rate=_rate(total_value - total_cost, total_cost),
            by_market=buckets,
            positions=positions,
            source=self.gw.broker.name,
        )
