"""자산 관리 확장 기능의 SQLite 저장소 (부채, 목표 비중, 현금흐름, 부동산 연동, 설정값, 일별 부채 합계)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

KST = ZoneInfo("Asia/Seoul")

SCHEMA = """
CREATE TABLE IF NOT EXISTS liability (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    balance TEXT NOT NULL,
    rate TEXT,
    monthly_payment TEXT,
    pay_day INTEGER,
    note TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cashflow (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    symbol TEXT,
    currency TEXT NOT NULL DEFAULT 'KRW',
    amount TEXT NOT NULL,
    months TEXT NOT NULL,
    pay_day INTEGER NOT NULL DEFAULT 15,
    tax_kind TEXT NOT NULL,
    note TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS realestate_link (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    manual_id INTEGER NOT NULL UNIQUE,
    lawd_cd TEXT NOT NULL,
    apt_name TEXT NOT NULL,
    umd_nm TEXT,
    area TEXT NOT NULL,
    area_tol TEXT NOT NULL DEFAULT '3',
    share TEXT NOT NULL DEFAULT '1',
    months INTEGER NOT NULL DEFAULT 6,
    sample INTEGER NOT NULL DEFAULT 3,
    last_price TEXT,
    last_deal_date TEXT,
    last_deals INTEGER,
    last_checked TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS wealth_kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_liability (
    day TEXT PRIMARY KEY,
    total_krw TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def _s(v) -> str | None:
    return None if v is None else str(v)


# ---- 부채 -----------------------------------------------------------------
class LiabilityKind(StrEnum):
    MORTGAGE = "MORTGAGE"
    CREDIT = "CREDIT"
    JEONSE = "JEONSE"
    CARD = "CARD"
    OTHER = "OTHER"


LIABILITY_LABEL = {
    LiabilityKind.MORTGAGE: "주택담보대출",
    LiabilityKind.CREDIT: "신용·기타대출",
    LiabilityKind.JEONSE: "받은 전세보증금",
    LiabilityKind.CARD: "카드 대금",
    LiabilityKind.OTHER: "기타 부채",
}


class LiabilityIn(BaseModel):
    kind: LiabilityKind
    name: str = Field(min_length=1, max_length=100)
    balance: Decimal = Field(ge=0)  # 남은 원금 (원)
    rate: Decimal | None = Field(default=None, ge=0, le=100)  # 연이율 %
    monthly_payment: Decimal | None = Field(default=None, ge=0)  # 월 상환액 (원리금)
    pay_day: int | None = Field(default=None, ge=1, le=31)
    note: str | None = Field(default=None, max_length=500)


class Liability(LiabilityIn):
    id: int
    updated_at: str


# ---- 현금흐름 -------------------------------------------------------------
class CashflowKind(StrEnum):
    DIVIDEND = "DIVIDEND"
    INTEREST = "INTEREST"
    RENT = "RENT"
    OTHER = "OTHER"


CASHFLOW_LABEL = {
    CashflowKind.DIVIDEND: "배당",
    CashflowKind.INTEREST: "이자",
    CashflowKind.RENT: "월세",
    CashflowKind.OTHER: "기타 수입",
}


class TaxKind(StrEnum):
    KR_DIV = "KR_DIV"  # 국내 배당 15.4% 원천징수
    US_DIV = "US_DIV"  # 미국 배당 15% 현지 원천징수
    INTEREST = "INTEREST"  # 이자 15.4%
    NONE = "NONE"  # 원천징수 없음 (월세 등)


TAX_LABEL = {
    TaxKind.KR_DIV: "국내 배당 15.4%",
    TaxKind.US_DIV: "미국 배당 15%",
    TaxKind.INTEREST: "이자 15.4%",
    TaxKind.NONE: "원천징수 없음",
}
WITHHOLD = {TaxKind.KR_DIV: Decimal("0.154"), TaxKind.US_DIV: Decimal("0.15"), TaxKind.INTEREST: Decimal("0.154"),
            TaxKind.NONE: Decimal(0)}


class CashflowIn(BaseModel):
    kind: CashflowKind
    name: str = Field(min_length=1, max_length=100)
    symbol: str | None = Field(default=None, max_length=30)
    currency: str = "KRW"
    amount: Decimal = Field(gt=0)  # 1회 지급액 (세전, currency 기준)
    months: list[int] = Field(min_length=1, max_length=12)  # 지급 월
    pay_day: int = Field(default=15, ge=1, le=31)
    tax_kind: TaxKind
    note: str | None = Field(default=None, max_length=500)

    @field_validator("currency")
    @classmethod
    def _cur(cls, v: str) -> str:
        v = v.upper()
        if v not in ("KRW", "USD"):
            raise ValueError("currency 는 KRW 또는 USD")
        return v

    @field_validator("months")
    @classmethod
    def _months(cls, v: list[int]) -> list[int]:
        if any(m < 1 or m > 12 for m in v):
            raise ValueError("지급 월은 1~12")
        return sorted(set(v))


class Cashflow(CashflowIn):
    id: int
    updated_at: str


# ---- 부동산 실거래가 연동 ----------------------------------------------------
class RealEstateLinkIn(BaseModel):
    manual_id: int
    lawd_cd: str = Field(pattern=r"^\d{5}$")
    apt_name: str = Field(min_length=1, max_length=100)
    umd_nm: str | None = Field(default=None, max_length=50)
    area: Decimal = Field(gt=0, le=1000)  # 전용면적 ㎡
    area_tol: Decimal = Field(default=Decimal(3), ge=0, le=50)
    share: Decimal = Field(default=Decimal(1), gt=0, le=1)  # 지분 (공동명의 0.5)
    months: int = Field(default=6, ge=1, le=24)
    sample: int = Field(default=3, ge=1, le=20)  # 최근 n건 평균


class RealEstateLink(RealEstateLinkIn):
    id: int
    last_price: Decimal | None = None  # 1채 기준 추정가 (원)
    last_deal_date: str | None = None
    last_deals: int | None = None
    last_checked: str | None = None
    last_error: str | None = None


class WealthStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    # -- kv
    def get_kv(self, k: str, default=None):
        with self._conn() as c:
            r = c.execute("SELECT v FROM wealth_kv WHERE k=?", (k,)).fetchone()
        return json.loads(r["v"]) if r else default

    def set_kv(self, k: str, v) -> None:
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO wealth_kv VALUES (?,?)", (k, json.dumps(v, ensure_ascii=False)))

    # -- 부채
    def liabilities(self) -> list[Liability]:
        with self._conn() as c:
            return [Liability(**dict(r)) for r in c.execute("SELECT * FROM liability ORDER BY kind, id")]

    def _lvals(self, a: LiabilityIn):
        return (a.kind.value, a.name, str(a.balance), _s(a.rate), _s(a.monthly_payment), a.pay_day, a.note, now_iso())

    def add_liability(self, a: LiabilityIn) -> Liability:
        with self._conn() as c:
            i = c.execute("INSERT INTO liability (kind,name,balance,rate,monthly_payment,pay_day,note,updated_at) "
                          "VALUES (?,?,?,?,?,?,?,?)", self._lvals(a)).lastrowid
        return next(x for x in self.liabilities() if x.id == i)

    def update_liability(self, id_: int, a: LiabilityIn) -> Liability | None:
        with self._conn() as c:
            n = c.execute("UPDATE liability SET kind=?,name=?,balance=?,rate=?,monthly_payment=?,pay_day=?,note=?,"
                          "updated_at=? WHERE id=?", (*self._lvals(a), id_)).rowcount
        return next((x for x in self.liabilities() if x.id == id_), None) if n else None

    def delete_liability(self, id_: int) -> bool:
        with self._conn() as c:
            return c.execute("DELETE FROM liability WHERE id=?", (id_,)).rowcount > 0

    def save_daily_liability(self, day: str, total: Decimal) -> None:
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO daily_liability VALUES (?,?)", (day, str(total)))

    def daily_liabilities(self) -> dict[str, float]:
        with self._conn() as c:
            return {r["day"]: float(r["total_krw"]) for r in c.execute("SELECT * FROM daily_liability")}

    # -- 현금흐름
    @staticmethod
    def _cf(r: sqlite3.Row) -> Cashflow:
        d = dict(r)
        d["months"] = [int(x) for x in d["months"].split(",") if x]
        return Cashflow(**d)

    def cashflows(self) -> list[Cashflow]:
        with self._conn() as c:
            return [self._cf(r) for r in c.execute("SELECT * FROM cashflow ORDER BY kind, id")]

    def _cvals(self, a: CashflowIn):
        return (a.kind.value, a.name, a.symbol, a.currency, str(a.amount), ",".join(map(str, a.months)), a.pay_day,
                a.tax_kind.value, a.note, now_iso())

    def add_cashflow(self, a: CashflowIn) -> Cashflow:
        with self._conn() as c:
            i = c.execute("INSERT INTO cashflow (kind,name,symbol,currency,amount,months,pay_day,tax_kind,note,updated_at)"
                          " VALUES (?,?,?,?,?,?,?,?,?,?)", self._cvals(a)).lastrowid
        return next(x for x in self.cashflows() if x.id == i)

    def update_cashflow(self, id_: int, a: CashflowIn) -> Cashflow | None:
        with self._conn() as c:
            n = c.execute("UPDATE cashflow SET kind=?,name=?,symbol=?,currency=?,amount=?,months=?,pay_day=?,tax_kind=?,"
                          "note=?,updated_at=? WHERE id=?", (*self._cvals(a), id_)).rowcount
        return next((x for x in self.cashflows() if x.id == id_), None) if n else None

    def delete_cashflow(self, id_: int) -> bool:
        with self._conn() as c:
            return c.execute("DELETE FROM cashflow WHERE id=?", (id_,)).rowcount > 0

    # -- 부동산 연동
    def links(self) -> list[RealEstateLink]:
        with self._conn() as c:
            return [RealEstateLink(**dict(r)) for r in c.execute("SELECT * FROM realestate_link ORDER BY id")]

    def link(self, id_: int) -> RealEstateLink | None:
        return next((x for x in self.links() if x.id == id_), None)

    def upsert_link(self, a: RealEstateLinkIn) -> RealEstateLink:
        vals = (a.manual_id, a.lawd_cd, a.apt_name.strip(), (a.umd_nm or "").strip() or None, str(a.area),
                str(a.area_tol), str(a.share), a.months, a.sample)
        with self._conn() as c:
            c.execute(
                "INSERT INTO realestate_link (manual_id,lawd_cd,apt_name,umd_nm,area,area_tol,share,months,sample) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(manual_id) DO UPDATE SET lawd_cd=excluded.lawd_cd,"
                "apt_name=excluded.apt_name,umd_nm=excluded.umd_nm,area=excluded.area,area_tol=excluded.area_tol,"
                "share=excluded.share,months=excluded.months,sample=excluded.sample", vals)
        return next(x for x in self.links() if x.manual_id == a.manual_id)

    def record_link_result(self, id_: int, *, price=None, deal_date=None, deals=None, error=None) -> None:
        with self._conn() as c:
            if error:
                c.execute("UPDATE realestate_link SET last_checked=?, last_error=? WHERE id=?", (now_iso(), error, id_))
            else:
                c.execute("UPDATE realestate_link SET last_price=?, last_deal_date=?, last_deals=?, last_checked=?, "
                          "last_error=NULL WHERE id=?", (_s(price), deal_date, deals, now_iso(), id_))

    def delete_link(self, id_: int) -> bool:
        with self._conn() as c:
            return c.execute("DELETE FROM realestate_link WHERE id=?", (id_,)).rowcount > 0
