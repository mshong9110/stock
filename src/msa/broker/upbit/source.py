"""업비트 보유 자산을 Position 으로 변환. 주문 기능은 없습니다(조회 전용)."""

from __future__ import annotations

from decimal import Decimal

from msa.assets.models import AssetClass, Position
from msa.broker.upbit.client import UpbitClient


def _d(v) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal(0)


class UpbitSource:
    name = "upbit"
    label = "업비트"

    def __init__(self, client: UpbitClient):
        self.client = client
        self._markets: set[str] | None = None

    async def _known_markets(self) -> set[str]:
        if self._markets is None:
            self._markets = {m["market"] for m in await self.client.get_markets()}
        return self._markets

    async def positions(self) -> list[Position]:
        accounts = await self.client.get_accounts()
        out: list[Position] = []
        coins = []
        for a in accounts:
            qty = _d(a.get("balance")) + _d(a.get("locked"))
            if qty <= 0:
                continue
            if a["currency"] == "KRW":
                out.append(Position(source=self.name, asset_class=AssetClass.CASH, symbol="KRW", name="업비트 원화",
                                    currency="KRW", value=qty, cost=qty))
            else:
                coins.append((a, qty))

        known = await self._known_markets() if coins else set()
        markets = [f"{a.get('unit_currency') or 'KRW'}-{a['currency']}" for a, _ in coins]
        wanted = [m for m in markets if m in known and m.startswith("KRW-")]
        prices = {t["market"]: _d(t["trade_price"]) for t in (await self.client.get_tickers(wanted) if wanted else [])}

        for (a, qty), m in zip(coins, markets):
            price = prices.get(m)
            avg = _d(a.get("avg_buy_price")) or None
            out.append(
                Position(
                    source=self.name,
                    asset_class=AssetClass.CRYPTO,
                    symbol=a["currency"],
                    name=a["currency"],
                    currency="KRW",
                    quantity=qty,
                    avg_price=avg,
                    last_price=price,
                    value=qty * price if price is not None else Decimal(0),
                    cost=qty * avg if avg is not None else None,
                    note=None if price is not None else "원화 시세 없음",
                )
            )
        return out

    async def aclose(self) -> None:
        await self.client.aclose()


class MockUpbitSource:
    name = "upbit"
    label = "업비트 (모의)"

    _FIXTURE = [("BTC", "0.052", "95000000", "142500000"), ("ETH", "1.2", "4200000", "5310000"), ("XRP", "1500", "800", "3120")]

    async def positions(self) -> list[Position]:
        out = [Position(source=self.name, asset_class=AssetClass.CASH, symbol="KRW", name="업비트 원화",
                        currency="KRW", value=Decimal(1250000), cost=Decimal(1250000))]
        for sym, q, avg, px in self._FIXTURE:
            q, avg, px = Decimal(q), Decimal(avg), Decimal(px)
            out.append(Position(source=self.name, asset_class=AssetClass.CRYPTO, symbol=sym, name=sym, currency="KRW",
                                quantity=q, avg_price=avg, last_price=px, value=q * px, cost=q * avg))
        return out

    async def aclose(self) -> None:
        return None
