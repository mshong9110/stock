"""SQLite 일별 스냅샷. 같은 날짜는 마지막 값으로 덮어씁니다."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from msa.portfolio.service import PortfolioView

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_snapshot (
    day TEXT NOT NULL,
    source TEXT NOT NULL,
    total_value_krw TEXT NOT NULL,
    total_cost_krw TEXT NOT NULL,
    usd_krw TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (day, source)
);
CREATE TABLE IF NOT EXISTS position_snapshot (
    day TEXT NOT NULL,
    source TEXT NOT NULL,
    symbol TEXT NOT NULL,
    quantity TEXT NOT NULL,
    last_price TEXT,
    value_krw TEXT NOT NULL,
    cost_krw TEXT NOT NULL,
    PRIMARY KEY (day, source, symbol)
);
"""


class SnapshotStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def save(self, v: PortfolioView) -> None:
        day = v.as_of.date().isoformat()
        with self._conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO daily_snapshot VALUES (?,?,?,?,?,?)",
                (day, v.source, str(v.total_value_krw), str(v.total_cost_krw), str(v.usd_krw), v.as_of.isoformat()),
            )
            c.execute("DELETE FROM position_snapshot WHERE day=? AND source=?", (day, v.source))
            c.executemany(
                "INSERT INTO position_snapshot VALUES (?,?,?,?,?,?,?)",
                [
                    (day, v.source, p.symbol, str(p.quantity), str(p.last_price) if p.last_price is not None else None,
                     str(p.value_krw), str(p.cost_krw))
                    for p in v.positions
                ],
            )

    def history(self, source: str, limit: int = 365) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT day, total_value_krw, total_cost_krw, usd_krw FROM daily_snapshot "
                "WHERE source=? ORDER BY day DESC LIMIT ?",
                (source, limit),
            ).fetchall()
        return [
            {"day": d, "total_value_krw": float(v), "total_cost_krw": float(c_), "usd_krw": float(fx)}
            for d, v, c_, fx in reversed(rows)
        ]
