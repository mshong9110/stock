"""SQLite 일별 전체 자산 스냅샷. 같은 날짜는 마지막 값으로 덮어씁니다."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from msa.portfolio.service import PortfolioView

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_total (
    day TEXT PRIMARY KEY,
    total_value_krw TEXT NOT NULL,
    total_cost_krw TEXT NOT NULL,
    usd_krw TEXT,
    by_class TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class SnapshotStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with sqlite3.connect(path) as c:
            c.executescript(SCHEMA)

    def save(self, v: PortfolioView) -> None:
        if not any(s.ok for s in v.sources):
            return  # 모든 출처가 실패한 날은 저장하지 않음
        by_class = {b.key: float(b.value_krw) for b in v.by_class}
        with sqlite3.connect(self.path) as c:
            c.execute(
                "INSERT OR REPLACE INTO daily_total VALUES (?,?,?,?,?,?)",
                (v.as_of.date().isoformat(), str(v.total_value_krw), str(v.total_cost_krw),
                 str(v.usd_krw) if v.usd_krw is not None else None, json.dumps(by_class), v.as_of.isoformat()),
            )

    def history(self, limit: int = 365) -> list[dict]:
        with sqlite3.connect(self.path) as c:
            rows = c.execute(
                "SELECT day, total_value_krw, total_cost_krw, by_class FROM daily_total ORDER BY day DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {"day": d, "total_value_krw": float(v), "total_cost_krw": float(c_), "by_class": json.loads(bc)}
            for d, v, c_, bc in reversed(rows)
        ]
