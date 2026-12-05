"""자산 관리 확장 기능을 런타임(포트폴리오, 설정)에 연결하는 서비스와 백그라운드 작업."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal

from msa.assets.manual import ManualAssetIn, ManualAssetStore
from msa.assets.models import AssetClass
from msa.portfolio.service import PortfolioView
from msa.wealth import analytics as A
from msa.wealth import realestate as R
from msa.wealth.store import (
    KST,
    CashflowIn,
    CashflowKind,
    LiabilityIn,
    LiabilityKind,
    RealEstateLinkIn,
    TaxKind,
    WealthStore,
)

log = logging.getLogger("msa.wealth")

SNAPSHOT_CHECK_SEC = 30 * 60
REALESTATE_EVERY_DAYS = 7


class WealthService:
    def __init__(self, rt):
        self.rt = rt
        self._store: WealthStore | None = None
        self._task: asyncio.Task | None = None
        self._re_lock = asyncio.Lock()

    # ---- 저장소 (모의/실데이터 DB 전환 따라감) ---------------------------------
    @property
    def store(self) -> WealthStore:
        path = self.rt.settings.db_path
        if self._store is None or self._store.path != path:
            self._store = WealthStore(path)
            if self.rt.settings.mock:
                seed_demo(self._store, ManualAssetStore(path))
        return self._store

    def manual(self) -> ManualAssetStore:
        return ManualAssetStore(self.rt.settings.db_path)

    async def view(self, force: bool = False) -> PortfolioView:
        return await self.rt.cache.get(force=force)

    def on_view(self, v: PortfolioView) -> None:
        """포트폴리오 스냅샷이 저장될 때 같은 날짜의 부채 합계도 기록."""
        if not any(s.ok for s in v.sources):
            return
        st = self.store
        if self.rt.settings.mock:
            seed_demo_history(st, v)
        st.save_daily_liability(v.as_of.date().isoformat(), sum((x.balance for x in st.liabilities()), Decimal(0)))

    # ---- 계산 ---------------------------------------------------------------
    async def summary(self) -> dict:
        return A.net_worth(await self.view(), self.store.liabilities())

    def daily(self, days: int = 3650) -> list[dict]:
        return A.daily_series(self.rt.snapshots.history(limit=days), self.store.daily_liabilities())

    def targets(self) -> dict:
        return self.store.get_kv("alloc", {"targets": A.DEFAULT_TARGETS, "band": 5.0, "exclude_real_estate": False})

    async def allocation(self, extra: Decimal = Decimal(0)) -> dict:
        t = self.targets()
        out = A.allocation(await self.view(), t["targets"], float(t.get("band", 5)), bool(t.get("exclude_real_estate")),
                           extra)
        out["saved"] = self.store.get_kv("alloc") is not None
        return out

    async def calendar(self, year: int) -> dict:
        v = await self.view()
        return A.cashflow_calendar(year, self.store.cashflows(), self.store.liabilities(), v.usd_krw)

    def tax_inputs(self) -> dict:
        return self.store.get_kv("tax_inputs", {"year": date.today().year, "realized_ytd": "0", "other_fin_income": "0"})

    async def tax(self) -> dict:
        v = await self.view()
        inp = self.tax_inputs()
        year = date.today().year
        if int(inp.get("year", year)) != year:  # 해가 바뀌면 실현손익 입력을 초기화
            inp = {"year": year, "realized_ytd": "0", "other_fin_income": inp.get("other_fin_income", "0")}
        items = self.store.cashflows()
        cal = A.cashflow_calendar(year, items, [], v.usd_krw)
        out = A.tax_estimate(v, cal, A.gross_by_tax_kind(items, v.usd_krw), Decimal(str(inp["realized_ytd"])),
                             Decimal(str(inp["other_fin_income"])))
        out["inputs"] = inp
        out["usd_krw"] = v.usd_krw
        return out

    # ---- 부동산 -------------------------------------------------------------
    def molit(self):
        if self.rt.settings.mock:
            return R.MockMolitClient()
        return R.MolitClient(self.rt.settings.molit_service_key.get_secret_value())

    async def re_preview(self, cond: dict) -> dict:
        c = self.molit()
        try:
            deals = await R.find_deals(c, cond)
        finally:
            await c.aclose()
        share = Decimal(str(cond.get("share") or 1))
        est = R.estimate(deals, int(cond.get("sample") or 3))
        return {"deals": deals[:30], "estimate_krw": est, "value_krw": est * share if est else None}

    async def re_complexes(self, lawd_cd: str) -> list[dict]:
        c = self.molit()
        try:
            return await R.complexes(c, lawd_cd)
        finally:
            await c.aclose()

    async def re_test(self) -> list[dict]:
        s = self.rt.settings
        if not s.mock and not s.molit_service_key.get_secret_value():
            return [{"step": "키 확인", "ok": False, "detail": "서비스키를 먼저 저장하세요."}]
        c = self.molit()
        try:
            ymd = R.month_list(2)[1]  # 지난달 (이번 달은 신고 전이라 적을 수 있음)
            d = await c.deals("11680", ymd)
            return [{"step": "실거래가 조회", "ok": True, "detail": f"서울 강남구 {ymd[:4]}년 {ymd[4:]}월 {len(d):,}건"}]
        except Exception as e:  # noqa: BLE001
            return [{"step": "실거래가 조회", "ok": False, "detail": str(e)[:400]}]
        finally:
            await c.aclose()

    async def re_update(self, ids: list[int] | None = None) -> list[dict]:
        """연동된 부동산의 평가금액을 최근 실거래가로 갱신."""
        async with self._re_lock:
            st, man = self.store, self.manual()
            links = [x for x in st.links() if ids is None or x.id in ids]
            results = []
            if not links:
                return results
            try:
                c = self.molit()
            except R.MolitError as e:
                for x in links:
                    st.record_link_result(x.id, error=str(e))
                return [{"id": x.id, "ok": False, "error": str(e)} for x in links]
            try:
                for x in links:
                    a = man.get(x.manual_id)
                    if a is None:
                        st.record_link_result(x.id, error="연결된 자산이 삭제되었습니다.")
                        results.append({"id": x.id, "ok": False, "error": "자산 없음"})
                        continue
                    try:
                        deals = await R.find_deals(c, x)
                    except Exception as e:  # noqa: BLE001
                        st.record_link_result(x.id, error=str(e)[:400])
                        results.append({"id": x.id, "ok": False, "error": str(e)[:400]})
                        continue
                    est = R.estimate(deals, x.sample)
                    if est is None:
                        msg = f"최근 {x.months}개월 안에 조건에 맞는 거래가 없습니다. 기간·면적 범위를 넓혀 보세요."
                        st.record_link_result(x.id, error=msg)
                        results.append({"id": x.id, "ok": False, "error": msg})
                        continue
                    value = (est * x.share).quantize(Decimal(1))
                    n = min(len(deals), x.sample)
                    note = f"실거래가 자동 · 최근 {n}건 중앙값 · {deals[0]['date']}"
                    man.update(a.id, ManualAssetIn(**{**a.model_dump(include=set(ManualAssetIn.model_fields)),
                                                      "value": value, "note": note}))
                    st.record_link_result(x.id, price=est, deal_date=deals[0]["date"], deals=len(deals))
                    results.append({"id": x.id, "ok": True, "old_value": a.value, "new_value": value})
            finally:
                await c.aclose()
            st.set_kv("realestate_last_run", datetime.now(KST).isoformat(timespec="seconds"))
            self.rt.cache.invalidate()
            return results

    # ---- 백그라운드: 매일 스냅샷, 주 1회 실거래가 ----------------------------------
    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def tick(self) -> None:
        today = datetime.now(KST).date().isoformat()
        hist = self.rt.snapshots.history(limit=1)
        if not hist or hist[-1]["day"] != today:
            await self.view(force=True)  # 오늘 스냅샷 기록 (on_view 에서 부채도 기록)
        s = self.rt.settings
        if self.store.links() and (s.mock or s.molit_service_key.get_secret_value()):
            last = self.store.get_kv("realestate_last_run")
            if not last or datetime.fromisoformat(last) < datetime.now(KST) - timedelta(days=REALESTATE_EVERY_DAYS):
                await self.re_update()

    async def _loop(self) -> None:
        await asyncio.sleep(10)
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("wealth background tick failed: %s", e)
            await asyncio.sleep(SNAPSHOT_CHECK_SEC)


# ---- 모의 모드 예시 데이터 ------------------------------------------------------
def seed_demo(st: WealthStore, man: ManualAssetStore) -> None:
    if st.get_kv("demo_seeded"):
        return
    st.set_kv("demo_seeded", True)
    D = Decimal
    st.add_liability(LiabilityIn(kind=LiabilityKind.MORTGAGE, name="예시) 주택담보대출", balance=D(320_000_000),
                                 rate=D("4.1"), monthly_payment=D(1_650_000), pay_day=25))
    st.add_liability(LiabilityIn(kind=LiabilityKind.CARD, name="예시) 이번 달 카드값", balance=D(1_240_000),
                                 monthly_payment=D(1_240_000), pay_day=14))
    for cf in [
        CashflowIn(kind=CashflowKind.DIVIDEND, name="삼성전자", symbol="005930", amount=D(361 * 120),
                   months=[2, 5, 8, 11], pay_day=20, tax_kind=TaxKind.KR_DIV),
        CashflowIn(kind=CashflowKind.DIVIDEND, name="애플", symbol="AAPL", currency="USD", amount=D("3.12"),
                   months=[2, 5, 8, 11], pay_day=15, tax_kind=TaxKind.US_DIV),
        CashflowIn(kind=CashflowKind.DIVIDEND, name="Vanguard S&P 500 ETF", symbol="VOO", currency="USD",
                   amount=D("11.7"), months=[3, 6, 9, 12], pay_day=28, tax_kind=TaxKind.US_DIV),
        CashflowIn(kind=CashflowKind.INTEREST, name="예시) 정기예금 이자", amount=D(87_500), months=list(range(1, 13)),
                   pay_day=1, tax_kind=TaxKind.INTEREST),
    ]:
        st.add_cashflow(cf)
    apt = next((a for a in man.list() if a.asset_class == AssetClass.REAL_ESTATE), None)
    if apt:
        st.upsert_link(RealEstateLinkIn(manual_id=apt.id, lawd_cd="11680", apt_name="예시래미안", area=D("84.97")))
    st.set_kv("alloc", {"targets": {"STOCK": 50, "CRYPTO": 10, "REAL_ESTATE": 0, "CASH": 35, "OTHER": 5},
                        "band": 5.0, "exclude_real_estate": True})


def seed_demo_history(st: WealthStore, v: PortfolioView, days: int = 420) -> None:
    """추이 화면을 보여 주기 위한 가상의 과거 스냅샷 (모의 DB 에만). 마지막 날이 현재 모의 자산과 이어지게 맞춥니다."""
    if st.get_kv("demo_history"):
        return
    st.set_kv("demo_history", True)
    rnd = random.Random(7)
    end = v.as_of.date()
    vol = {"STOCK_KR": 0.012, "STOCK_US": 0.013, "CRYPTO": 0.03, "REAL_ESTATE": 0.0, "CASH": 0.0, "OTHER": 0.006}
    mu = {"STOCK_KR": 0.0004, "STOCK_US": 0.0007, "CRYPTO": 0.0008, "REAL_ESTATE": 0.00025, "CASH": 0.0, "OTHER": 0.0003}
    shape = {k: [1.0] for k in vol}
    contrib = [0.0]
    for i in range(1, days + 1):
        d = end - timedelta(days=days - i)
        for k in vol:
            shape[k].append(shape[k][-1] * (1 + rnd.gauss(mu[k], vol[k])))
        contrib.append(contrib[-1] + (400_000 if d.day == 10 else 0))
    cur = {b.key: float(b.value_krw) for b in v.by_class}
    debt_now = float(sum((x.balance for x in st.liabilities()), Decimal(0)))
    rows, lrows = [], []
    for i in range(days):  # 오늘은 실제 스냅샷이 기록하므로 제외
        d = end - timedelta(days=days - i)
        by = {}
        for k, val in cur.items():
            sh = shape.get(k, [1.0] * (days + 1))
            # 적립식 매수 효과: 과거로 갈수록 주식 원금·평가액이 작아지게
            base = val * sh[i] / sh[-1]
            if k.startswith("STOCK"):
                base -= (contrib[-1] - contrib[i]) * (0.5 if k == "STOCK_KR" else 0.5)
            by[k] = max(0.0, base)
        total = sum(by.values())
        cost = float(v.total_cost_krw) - (contrib[-1] - contrib[i])
        rows.append((d.isoformat(), str(round(total)), str(round(cost)), "1400", json.dumps(by), d.isoformat()))
        debt = debt_now + (days - i) * 2_000 + 300_000 * math.sin(i / 9)
        lrows.append((d.isoformat(), str(round(debt))))
    with sqlite3.connect(st.path) as c:
        c.executemany("INSERT OR IGNORE INTO daily_total VALUES (?,?,?,?,?,?)", rows)
        c.executemany("INSERT OR IGNORE INTO daily_liability VALUES (?,?)", lrows)
