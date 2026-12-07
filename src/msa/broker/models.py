"""브로커 중립 도메인 모델. 상위 로직(포트폴리오, 규칙 엔진, MCP)은 이 모델만 사용합니다."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel


class Market(StrEnum):
    KR = "KR"
    US = "US"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    LIMIT = "LIMIT"
    MARKET = "MARKET"


class Account(BaseModel):
    seq: int
    type: str
    raw: dict = {}


class Quote(BaseModel):
    symbol: str
    last_price: Decimal | None
    currency: str | None
    timestamp: datetime | None = None


class Holding(BaseModel):
    symbol: str
    name: str
    market: str | None
    currency: str | None
    quantity: Decimal
    last_price: Decimal | None
    avg_price: Decimal | None
    market_value: Decimal | None
    profit_loss: Decimal | None
    profit_rate: Decimal | None  # 소수비율 0.1077 = 10.77%


class PortfolioSnapshot(BaseModel):
    """통화별 합계 + 종목 목록."""

    purchase_krw: Decimal = Decimal(0)
    purchase_usd: Decimal | None = None
    holdings: list[Holding] = []
    # 통화별 현금 (토스: 주문 가능 금액). 0 인 통화는 넣지 않습니다.
    cash: dict[str, Decimal] = {}


class OrderRequest(BaseModel):
    symbol: str
    side: Side
    order_type: OrderType
    quantity: Decimal | None = None
    price: Decimal | None = None
    amount: Decimal | None = None  # 미국 소수점 매수용 금액 주문
