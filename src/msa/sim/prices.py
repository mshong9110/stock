"""과거 일봉 캐시.

- 토스증권 일봉(분할 반영, 배당 미반영)을 SQLite 에 쌓아 두고, 다음부터는 마지막 날짜 이후만 이어 받습니다.
- 원/달러 환율은 FRED(DEXKOUS, 미 연준 H.10) 일별 값. 최근 며칠은 FRED 발표가 늦어 토스증권 현재 환율로 채웁니다.
- 모의 모드는 네트워크 없이 그럴듯한 가상 일봉을 만듭니다.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from msa.market import data as D
from msa.sim.universe import ASSETS, BY_SYMBOL, FX

log = logging.getLogger(__name__)

MAX_PAGES = 25  # 200개씩, 최대 약 20년
STALE_SEC = 6 * 3600

Row = tuple  # (date, open, high, low, close)


class PriceStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS sim_bars (
                    symbol TEXT NOT NULL, d TEXT NOT NULL, o REAL NOT NULL, c REAL NOT NULL,
                    h REAL, l REAL, PRIMARY KEY (symbol, d));
                CREATE TABLE IF NOT EXISTS sim_meta (
                    symbol TEXT PRIMARY KEY, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS sim_paper (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, strategy TEXT NOT NULL, start TEXT NOT NULL,
                    capital REAL NOT NULL, version TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sim_opt (
                    k TEXT PRIMARY KEY, created_at TEXT NOT NULL, data TEXT NOT NULL);
                """
            )
            cols = {r[1] for r in c.execute("PRAGMA table_info(sim_bars)")}
            for col in ("h", "l", "v"):  # 이전 버전 캐시: 고가·저가 칸 추가 (다음 갱신 때 전체를 다시 받음)
                if col not in cols:
                    c.execute(f"ALTER TABLE sim_bars ADD COLUMN {col} REAL")

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def upsert(self, symbol: str, rows: list[Row]) -> None:
        with self._db() as c:
            c.executemany(
                "INSERT OR REPLACE INTO sim_bars(symbol, d, o, h, l, c, v) VALUES (?,?,?,?,?,?,?)",
                [(symbol, r[0].isoformat(), float(r[1]), float(r[2]), float(r[3]), float(r[4]),
                  float(r[5]) if len(r) > 5 and r[5] is not None else None) for r in rows],
            )
            c.execute("INSERT OR REPLACE INTO sim_meta(symbol, updated_at) VALUES (?,?)", (symbol, time.time()))

    def load(self, symbols: list[str], since: date | None = None) -> dict[str, list[Row]]:
        out: dict[str, list[Row]] = {s: [] for s in symbols}
        q = "SELECT symbol, d, o, h, l, c FROM sim_bars WHERE symbol IN (%s)" % ",".join("?" * len(symbols))
        args: list[Any] = list(symbols)
        if since:
            q += " AND d >= ?"
            args.append(since.isoformat())
        with self._db() as c:
            for sym, d, o, h, lo, cl in c.execute(q + " ORDER BY symbol, d", args):
                out[sym].append((date.fromisoformat(d), o, h if h is not None else max(o, cl),
                                 lo if lo is not None else min(o, cl), cl))
        return out

    def load_volume(self, symbols: list[str]) -> dict[str, dict[date, float]]:
        """거래량 (개별 종목 실험용). 없으면 빈 값."""
        out: dict[str, dict[date, float]] = {s: {} for s in symbols}
        q = "SELECT symbol, d, v FROM sim_bars WHERE v IS NOT NULL AND symbol IN (%s)" % ",".join("?" * len(symbols))
        with self._db() as c:
            for sym, d, v in c.execute(q, symbols):
                out[sym][date.fromisoformat(d)] = v
        return out

    def summary(self) -> dict[str, dict]:
        with self._db() as c:
            rows = c.execute(
                "SELECT b.symbol, MIN(b.d), MAX(b.d), COUNT(*), m.updated_at, SUM(b.h IS NULL) FROM sim_bars b "
                "LEFT JOIN sim_meta m ON m.symbol = b.symbol GROUP BY b.symbol"
            ).fetchall()
        return {r[0]: {"first": r[1], "last": r[2], "count": r[3], "updated_at": r[4], "no_hl": r[5] or 0}
                for r in rows}

    # ---- AI 판단 기록 ----
    # ---- 수식 전략 계수 (연도별 최적화 결과) ----
    def opt_get(self, k: str) -> dict | None:
        import json as _json

        with self._db() as c:
            row = c.execute("SELECT data, created_at FROM sim_opt WHERE k = ?", (k,)).fetchone()
        return {**_json.loads(row[0]), "created_at": row[1]} if row else None

    def opt_save(self, k: str, data: dict) -> None:
        import json as _json

        with self._db() as c:
            c.execute("INSERT OR REPLACE INTO sim_opt(k, created_at, data) VALUES (?,?,?)",
                      (k, time.strftime("%Y-%m-%dT%H:%M:%S"), _json.dumps(data)))

    # ---- 모의투자 계좌 ----
    def paper_list(self) -> list[dict]:
        with self._db() as c:
            rows = c.execute("SELECT id, strategy, start, capital, version, created_at FROM sim_paper ORDER BY id").fetchall()
        return [dict(zip(("id", "strategy", "start", "capital", "version", "created_at"), r)) for r in rows]

    def paper_add(self, strategy: str, start: date, capital: float, version: str) -> int:
        with self._db() as c:
            cur = c.execute(
                "INSERT INTO sim_paper(strategy, start, capital, version, created_at) VALUES (?,?,?,?,?)",
                (strategy, start.isoformat(), capital, version, time.strftime("%Y-%m-%dT%H:%M:%S")),
            )
            return int(cur.lastrowid)

    def paper_delete(self, id_: int) -> bool:
        with self._db() as c:
            return c.execute("DELETE FROM sim_paper WHERE id = ?", (id_,)).rowcount > 0


# ---- 가져오기 -----------------------------------------------------------------
async def fetch_toss(client, symbol: str, after: date | None) -> list[Row]:
    """after 이후(포함)만 필요하면 그 날짜에 닿을 때까지만 페이지를 넘깁니다."""
    bars: list = []
    before = None
    for _ in range(MAX_PAGES):
        params: dict[str, Any] = {"interval": "1d", "count": 200, "symbol": symbol}
        if before:
            params["before"] = before
        got, before, _cur = D.parse_toss_candles(await client.request("GET", "/api/v1/candles", params=params))
        bars += got
        if not got or not before:
            break
        if after and min(b[0] for b in got) <= after:
            break
    return [(b[0], b[1], b[2] or max(b[1], b[4]), b[3] or min(b[1], b[4]), b[4])
            for b in D._dedup(bars) if b[1] and b[4] and (after is None or b[0] >= after)]


async def fetch_toss_v(client, symbol: str, after: date | None) -> list[tuple]:
    """개별 종목용: (date, open, high, low, close, volume)."""
    out: dict[date, tuple] = {}
    before = None
    for _ in range(MAX_PAGES):
        params: dict[str, Any] = {"interval": "1d", "count": 200, "symbol": symbol}
        if before:
            params["before"] = before
        res = await client.request("GET", "/api/v1/candles", params=params)
        rows = (res.get("candles") or res.get("items") or []) if isinstance(res, dict) else (res or [])
        before = res.get("nextBefore") if isinstance(res, dict) else None
        got = []
        for r in rows:
            d = D._parse_day(r.get("timestamp") or r.get("date") or "")
            try:
                o, h, lo, c = (float(r.get(k) or 0) for k in ("openPrice", "highPrice", "lowPrice", "closePrice"))
                v = float(r.get("volume") or 0)
            except (TypeError, ValueError):
                continue
            if d and o > 0 and c > 0:
                got.append((d, o, h or max(o, c), lo or min(o, c), c, v))
        for b in got:
            out[b[0]] = b
        if not got or not before or (after and min(b[0] for b in got) <= after):
            break
    return [out[d] for d in sorted(out) if after is None or d >= after]


async def fetch_fx(http) -> list[Row]:
    s = await D.fetch_fred(http, "DEXKOUS", years=20)
    return [(d, v, v, v, v) for d, v in s.points]


def synthetic(symbol: str, start: date = date(2006, 1, 2), end: date | None = None) -> list[Row]:
    """모의 모드용 가상 일봉. 종목마다 다른 추세·변동성으로, 실행할 때마다 같은 값."""
    end = end or date.today()
    rng = random.Random(sum(ord(ch) * (i + 1) for i, ch in enumerate(symbol)))
    a = BY_SYMBOL.get(symbol)
    if symbol == FX:
        level, drift, vol = 1150.0, 0.00002, 0.005
    elif a and a.kind == "bond":
        level, drift, vol = 100.0, 0.00012, 0.004
    elif a and a.kind == "gold":
        level, drift, vol = 100.0, 0.0002, 0.009
    else:
        level, drift, vol = 100.0, rng.uniform(-0.0001, 0.0006), rng.uniform(0.010, 0.022)
    out: list[Row] = []
    d, px = start, level
    regime = 0.0
    while d <= end:
        if d.weekday() < 5:
            if rng.random() < 0.004:  # 가끔 장세 전환
                regime = rng.uniform(-0.0015, 0.0015)
            o = px * (1 + rng.gauss(0, vol * 0.3))
            if symbol == FX:
                px = px * (1 + rng.gauss(0, vol)) * (1 + (1250 - px) / 1250 * 0.002)
            else:
                px = max(1.0, px * math.exp(drift + regime + rng.gauss(0, vol)))
            span = abs(rng.gauss(0, vol * 0.6)) * px
            out.append((d, round(o, 4), round(max(o, px) + span, 4), round(max(0.5, min(o, px) - span), 4), round(px, 4)))
        d += timedelta(days=1)
    return out


class PriceUpdater:
    """백그라운드 갱신. 화면은 status 를 주기적으로 읽어 진행 상황을 보여줍니다."""

    def __init__(self, store: PriceStore, client_getter: Callable[[], Any], fx_now: Callable[[], Any] | None,
                 mock: bool, http_factory=D.new_http):
        self.store = store
        self._client = client_getter
        self._fx_now = fx_now
        self.mock = mock
        self._http_factory = http_factory
        self._task: asyncio.Task | None = None
        self.status: dict[str, Any] = {"running": False, "done": 0, "total": 0, "current": None,
                                       "errors": [], "finished_at": None}

    @property
    def symbols(self) -> list[str]:
        return [a.symbol for a in ASSETS]

    def is_stale(self) -> bool:
        info = self.store.summary()
        need = self.symbols + [FX]
        if any(s not in info or info[s].get("no_hl") for s in need):
            return True
        oldest = min(info[s]["updated_at"] or 0 for s in need)
        return time.time() - oldest > STALE_SEC

    def start(self) -> bool:
        if self._task and not self._task.done():
            return False
        self._task = asyncio.create_task(self.run())
        return True

    async def wait(self) -> None:
        if self._task:
            await self._task

    async def run(self) -> None:
        syms = self.symbols
        st = self.status
        st.update(running=True, done=0, total=len(syms) + 1, current=None, errors=[], finished_at=None)
        try:
            if self.mock:
                for s in syms + [FX]:
                    self.store.upsert(s, synthetic(s))
                    st["done"] += 1
                return
            client = self._client()
            if client is None:
                st["errors"].append("토스증권이 연동되지 않아 과거 시세를 받을 수 없습니다. 연동 설정에서 키를 넣어 주세요.")
                return
            info = self.store.summary()
            for s in syms:
                st["current"] = s
                last = info.get(s, {}).get("last") if not info.get(s, {}).get("no_hl") else None
                try:
                    rows = await fetch_toss(client, s, date.fromisoformat(last) - timedelta(days=7) if last else None)
                    self.store.upsert(s, rows)
                except Exception as e:  # noqa: BLE001 - 한 종목 실패가 전체를 막지 않게
                    log.warning("시세 받기 실패 %s: %s", s, e)
                    st["errors"].append(f"{BY_SYMBOL[s].name}({s}): {str(e) or type(e).__name__}"[:160])
                st["done"] += 1
            st["current"] = "원/달러 환율"
            try:
                async with self._http_factory() as http:
                    rows = await fetch_fx(http)
                if self._fx_now:
                    try:
                        now = float(await self._fx_now())
                        if rows and now > 0 and rows[-1][0] < date.today():
                            rows.append((date.today(), now, now, now, now))
                    except Exception:  # noqa: BLE001
                        pass
                self.store.upsert(FX, rows)
            except Exception as e:  # noqa: BLE001
                st["errors"].append(f"원/달러 환율(FRED): {str(e) or type(e).__name__}"[:160])
            st["done"] += 1
        finally:
            st.update(running=False, current=None, finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
