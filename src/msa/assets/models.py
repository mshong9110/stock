"""자산군 공통 모델. 주식·코인·부동산·현금 등 모든 자산을 같은 형태로 다룹니다."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel


class AssetClass(StrEnum):
    STOCK_KR = "STOCK_KR"
    STOCK_US = "STOCK_US"
    CRYPTO = "CRYPTO"
    REAL_ESTATE = "REAL_ESTATE"
    CASH = "CASH"
    OTHER = "OTHER"


ASSET_CLASS_LABEL = {
    AssetClass.STOCK_KR: "국내주식",
    AssetClass.STOCK_US: "미국주식",
    AssetClass.CRYPTO: "코인",
    AssetClass.REAL_ESTATE: "부동산",
    AssetClass.CASH: "현금",
    AssetClass.OTHER: "기타",
}


class Position(BaseModel):
    """한 출처의 한 자산. 금액은 currency(통화) 기준이며, 원화 환산은 포트폴리오 서비스가 합니다."""

    source: str  # toss | upbit | manual | mock-*
    asset_class: AssetClass
    symbol: str
    name: str
    currency: str  # KRW | USD
    quantity: Decimal | None = None
    avg_price: Decimal | None = None
    last_price: Decimal | None = None
    value: Decimal  # 평가금액 (currency 기준)
    cost: Decimal | None = None  # 원금 (모르면 None)
    note: str | None = None
    manual_id: int | None = None  # 직접 입력 자산의 id


class SourceInfo(BaseModel):
    name: str
    label: str
    ok: bool
    count: int = 0
    error: str | None = None
