"""토스증권 응답을 브로커 중립 도메인 모델로 변환하는 어댑터."""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

import httpx

from msa.broker.models import Account, Holding, OrderRequest, PortfolioSnapshot, Quote
from msa.broker.toss.client import TossClient
from msa.broker.toss.errors import TossApiError

log = logging.getLogger(__name__)


def _dec(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    return Decimal(str(v))


def _code(v: Any) -> str | None:
    # MarketCountry / Currency 는 문자열 또는 {"code": ...} 형태 모두 허용
    if isinstance(v, dict):
        return v.get("code") or v.get("value")
    return v


class TossBroker:
    name = "toss"

    def __init__(self, client: TossClient):
        self.client = client

    async def list_accounts(self) -> list[Account]:
        rows = await self.client.get_accounts()
        if isinstance(rows, dict):
            rows = rows.get("accounts") or rows.get("items") or []
        return [Account(seq=int(r["accountSeq"]), type=str(r.get("accountType", "")), raw=r) for r in rows]

    async def ensure_account(self) -> int:
        """설정에 계좌가 없으면 첫 번째 BROKERAGE 계좌를 선택합니다."""
        if self.client.account_seq is None:
            accounts = await self.list_accounts()
            brokerage = [a for a in accounts if a.type == "BROKERAGE"] or accounts
            if not brokerage:
                raise RuntimeError("조회 가능한 계좌가 없습니다.")
            self.client.account_seq = brokerage[0].seq
        return self.client.account_seq

    async def get_quotes(self, symbols: list[str]) -> list[Quote]:
        rows = await self.client.get_prices(symbols)
        return [
            Quote(
                symbol=r["symbol"],
                last_price=_dec(r.get("lastPrice")),
                currency=_code(r.get("currency")),
                timestamp=r.get("timestamp"),
            )
            for r in rows
        ]

    async def get_portfolio(self) -> PortfolioSnapshot:
        await self.ensure_account()
        d = await self.client.get_holdings()
        purchase = d.get("totalPurchaseAmount") or {}
        holdings = []
        for it in d.get("items", []):
            mv = it.get("marketValue") or {}
            pl = it.get("profitLoss") or {}
            holdings.append(
                Holding(
                    symbol=it["symbol"],
                    name=it.get("name", ""),
                    market=_code(it.get("marketCountry")),
                    currency=_code(it.get("currency")),
                    quantity=_dec(it.get("quantity")) or Decimal(0),
                    last_price=_dec(it.get("lastPrice")),
                    avg_price=_dec(it.get("averagePurchasePrice")),
                    market_value=_dec(mv.get("amount")),
                    profit_loss=_dec(pl.get("amount")),
                    profit_rate=_dec(pl.get("rate")),
                )
            )
        return PortfolioSnapshot(
            purchase_krw=_dec(purchase.get("krw")) or Decimal(0),
            purchase_usd=_dec(purchase.get("usd")),
            holdings=holdings,
            cash=await self._cash(),
        )

    async def _cash(self) -> dict[str, Decimal]:
        """통화별 현금 주문 가능 금액. 보유 종목 응답에는 예수금이 없어 buying-power 로 대신합니다.
        실패해도 보유 종목 조회는 살리기 위해 해당 통화만 빼고 경고를 남깁니다."""
        out: dict[str, Decimal] = {}
        for cur in ("KRW", "USD"):
            try:
                d = await self.client.get_buying_power(currency=cur)
            except (TossApiError, httpx.HTTPError) as e:
                log.warning("토스 %s 주문가능금액 조회 실패: %s", cur, e)
                continue
            amt = _dec((d or {}).get("cashBuyingPower"))
            if amt:
                out[cur] = amt
        return out

    async def get_usd_krw(self) -> Decimal:
        d = await self.client.get_exchange_rate("USD", "KRW")
        rate = _dec(d.get("midRate")) or _dec(d.get("rate"))
        if rate is None:
            raise RuntimeError("환율 응답에 midRate/rate 가 없습니다.")
        return rate

    async def place_order(self, order: OrderRequest) -> dict:
        await self.ensure_account()
        # 주문 요청 본문 필드명은 4단계(실주문)에서 공식 OrderApi 문서와 대조 후 확정합니다.
        raise NotImplementedError("실주문은 4단계에서 구현합니다.")

    async def aclose(self) -> None:
        await self.client.aclose()
