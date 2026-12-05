"""직접 입력 자산 (부동산, 예금·현금, 기타). 평가금액은 사용자가 갱신합니다."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

from msa.assets.models import AssetClass, Position

KST = ZoneInfo("Asia/Seoul")

SCHEMA = """
CREATE TABLE IF NOT EXISTS manual_asset (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_class TEXT NOT NULL,
    name TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'KRW',
    value TEXT NOT NULL,
    cost TEXT,
    quantity TEXT,
    note TEXT,
    updated_at TEXT NOT NULL
);
"""


class ManualAssetIn(BaseModel):
    asset_class: AssetClass
    name: str = Field(min_length=1, max_length=100)
    currency: str = "KRW"
    value: Decimal = Field(ge=0)
    cost: Decimal | None = Field(default=None, ge=0)
    quantity: Decimal | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("currency")
    @classmethod
    def _cur(cls, v: str) -> str:
        v = v.upper()
        if v not in ("KRW", "USD"):
            raise ValueError("currency 는 KRW 또는 USD")
        return v


class ManualAsset(ManualAssetIn):
    id: int
    updated_at: str


class ManualAssetStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    @staticmethod
    def _row(r: sqlite3.Row) -> ManualAsset:
        d = dict(r)
        return ManualAsset(**d)

    def list(self) -> list[ManualAsset]:
        with self._conn() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM manual_asset ORDER BY asset_class, id")]

    def get(self, id_: int) -> ManualAsset | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM manual_asset WHERE id=?", (id_,)).fetchone()
        return self._row(r) if r else None

    def _vals(self, a: ManualAssetIn):
        s = lambda v: str(v) if v is not None else None  # noqa: E731
        return (a.asset_class.value, a.name, a.currency, str(a.value), s(a.cost), s(a.quantity), a.note,
                datetime.now(KST).isoformat(timespec="seconds"))

    def create(self, a: ManualAssetIn) -> ManualAsset:
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO manual_asset (asset_class,name,currency,value,cost,quantity,note,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                self._vals(a),
            )
            new_id = cur.lastrowid
        return self.get(new_id)

    def update(self, id_: int, a: ManualAssetIn) -> ManualAsset | None:
        with self._conn() as c:
            n = c.execute(
                "UPDATE manual_asset SET asset_class=?,name=?,currency=?,value=?,cost=?,quantity=?,note=?,updated_at=? WHERE id=?",
                (*self._vals(a), id_),
            ).rowcount
        return self.get(id_) if n else None

    def delete(self, id_: int) -> bool:
        with self._conn() as c:
            return c.execute("DELETE FROM manual_asset WHERE id=?", (id_,)).rowcount > 0


class ManualSource:
    name = "manual"
    label = "직접 입력"

    def __init__(self, store: ManualAssetStore):
        self.store = store

    async def positions(self) -> list[Position]:
        return [
            Position(
                source=self.name,
                asset_class=a.asset_class,
                symbol=f"M{a.id}",
                name=a.name,
                currency=a.currency,
                quantity=a.quantity,
                value=a.value,
                cost=a.cost,
                note=a.note,
                manual_id=a.id,
            )
            for a in self.store.list()
        ]

    async def aclose(self) -> None:
        return None
