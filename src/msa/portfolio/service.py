"""전체 자산 포트폴리오: 여러 출처(토스증권, 업비트, 직접 입력)를 모아 원화로 환산합니다.

한 출처가 실패해도 나머지는 보여주고, 실패한 출처는 sources[].error 로 알립니다.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from msa.assets.models import ASSET_CLASS_LABEL, AssetClass, Position, SourceInfo
from msa.assets.sources import AssetSource

KST = ZoneInfo("Asia/Seoul")
ZERO = Decimal(0)


class PositionView(BaseModel):
    source: str
    asset_class: AssetClass
    symbol: str
    name: str
    currency: str
    quantity: Decimal | None
    avg_price: Decimal | None
    last_price: Decimal | None
    value_local: Decimal
    value_krw: Decimal
    cost_krw: Decimal | None
    pl_krw: Decimal | None
    pl_rate: Decimal | None
    weight: Decimal
    note: str | None = None
    manual_id: int | None = None


class Bucket(BaseModel):
    key: str
    label: str
    value_krw: Decimal
    cost_krw: Decimal
    pl_krw: Decimal
    pl_rate: Decimal | None
    weight: Decimal


class PortfolioView(BaseModel):
    as_of: datetime
    usd_krw: Decimal | None
    total_value_krw: Decimal
    total_cost_krw: Decimal  # 원금을 아는 자산만 합산
    total_pl_krw: Decimal
    total_pl_rate: Decimal | None
    by_class: list[Bucket]
    by_source: list[Bucket]
    sources: list[SourceInfo]
    positions: list[PositionView]
    warnings: list[str] = []


def _r(v: Decimal, q: str = "1") -> Decimal:
    return v.quantize(Decimal(q), rounding=ROUND_HALF_UP)


def _rate(pl: Decimal, cost: Decimal) -> Decimal | None:
    return _r(pl / cost, "0.0001") if cost else None


class PortfolioService:
    def __init__(self, sources: list[AssetSource], usd_krw: Callable[[], Awaitable[Decimal | None]]):
        self.sources = sources
        self._usd_krw = usd_krw

    async def _collect(self, src: AssetSource) -> tuple[SourceInfo, list[Position]]:
        try:
            ps = await src.positions()
            return SourceInfo(name=src.name, label=src.label, ok=True, count=len(ps)), ps
        except Exception as e:  # noqa: BLE001 - 출처별 실패를 화면에 표시
            return SourceInfo(name=src.name, label=src.label, ok=False, error=str(e)[:300]), []

    async def build(self) -> PortfolioView:
        results = await asyncio.gather(*(self._collect(s) for s in self.sources))
        infos = [i for i, _ in results]
        positions = [p for _, ps in results for p in ps]
        warnings: list[str] = []

        fx: Decimal | None = None
        if any(p.currency == "USD" for p in positions):
            try:
                fx = await self._usd_krw()
            except Exception as e:  # noqa: BLE001
                warnings.append(f"환율 조회 실패: {e}")
            if fx is None:
                warnings.append("USD/KRW 환율이 없어 달러 자산을 0원으로 계산했습니다. MSA_USD_KRW 를 설정하세요.")

        def krw(v: Decimal | None, cur: str) -> Decimal | None:
            if v is None:
                return None
            return v if cur == "KRW" else v * (fx or ZERO)

        rows = [(p, krw(p.value, p.currency) or ZERO, krw(p.cost, p.currency)) for p in positions]
        total = sum((r[1] for r in rows), ZERO)

        views = [
            PositionView(
                source=p.source, asset_class=p.asset_class, symbol=p.symbol, name=p.name, currency=p.currency,
                quantity=p.quantity, avg_price=p.avg_price, last_price=p.last_price,
                value_local=_r(p.value, "0.01"), value_krw=_r(vk),
                cost_krw=_r(ck) if ck is not None else None,
                pl_krw=_r(vk - ck) if ck is not None else None,
                pl_rate=_rate(vk - ck, ck) if ck is not None else None,
                weight=_r(vk / total, "0.0001") if total else ZERO,
                note=p.note, manual_id=p.manual_id,
            )
            for p, vk, ck in rows
        ]
        views.sort(key=lambda v: v.value_krw, reverse=True)

        def buckets(keyf, labelf, order) -> list[Bucket]:
            out = []
            for k in order:
                vs = [v for v in views if keyf(v) == k]
                if not vs:
                    continue
                val = sum((v.value_krw for v in vs), ZERO)
                with_cost = [v for v in vs if v.cost_krw is not None]
                c = sum((v.cost_krw for v in with_cost), ZERO)
                pl = sum((v.pl_krw for v in with_cost), ZERO)
                out.append(Bucket(key=k, label=labelf(k), value_krw=val, cost_krw=c, pl_krw=pl, pl_rate=_rate(pl, c),
                                  weight=_r(val / total, "0.0001") if total else ZERO))
            return out

        labels = {i.name: i.label for i in infos}
        by_class = buckets(lambda v: v.asset_class, lambda k: ASSET_CLASS_LABEL[k], list(AssetClass))
        by_source = buckets(lambda v: v.source, lambda k: labels.get(k, k), [i.name for i in infos])

        with_cost = [v for v in views if v.cost_krw is not None]
        tc = sum((v.cost_krw for v in with_cost), ZERO)
        tpl = sum((v.pl_krw for v in with_cost), ZERO)
        return PortfolioView(
            as_of=datetime.now(KST), usd_krw=fx, total_value_krw=_r(total), total_cost_krw=_r(tc),
            total_pl_krw=_r(tpl), total_pl_rate=_rate(tpl, tc), by_class=by_class, by_source=by_source,
            sources=infos, positions=views, warnings=warnings,
        )
