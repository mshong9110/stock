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
        self._nearby: dict = {"running": False, "progress": "", "error": None}
        self._nearby_task: asyncio.Task | None = None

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

    # ---- 내 집 찾기 -----------------------------------------------------------
    def home_profile(self) -> dict:
        from msa.wealth import home as H

        return {**H.DEFAULT_PROFILE, **(self.store.get_kv("home_profile") or {})}

    def home_save(self, prof: dict) -> dict:
        from msa.wealth import home as H

        cur = self.home_profile()
        cur.update({k: v for k, v in prof.items() if k in H.DEFAULT_PROFILE})
        self.store.set_kv("home_profile", cur)
        return cur

    async def home_funds(self) -> dict:
        """금융자산(부동산 제외)과 기존 대출의 연간 상환액."""
        v = await self.view()
        fin = {b.key: b.value_krw for b in v.by_class if b.key != "REAL_ESTATE"}
        liab = self.store.liabilities()
        annual = sum(((x.monthly_payment or (x.balance * (x.rate or 0) / 100 / 12)) * 12 for x in liab), Decimal(0))
        return {"financial_krw": sum(fin.values(), Decimal(0)),
                "by_class": [{"key": b.key, "label": b.label, "value_krw": b.value_krw} for b in v.by_class
                             if b.key != "REAL_ESTATE"],
                "debts_krw": sum((x.balance for x in liab), Decimal(0)), "existing_annual_krw": annual}

    async def home_summary(self) -> dict:
        from msa.wealth import home as H

        prof = self.home_profile()
        f = await self.home_funds()
        if prof.get("repay_existing"):
            f["existing_annual_krw"] = Decimal(0)
        cash = float(prof["cash"] if prof.get("cash") is not None else f["financial_krw"]) + float(prof.get("extra_cash") or 0)
        regions = []
        for r in prof.get("regions") or []:
            cd = r["lawd_cd"]
            reg = bool(r.get("regulated", H.is_regulated(cd)))
            cap = H.is_capital_area(cd)
            regions.append({"lawd_cd": cd, "name": R.regions().get(cd, cd), "regulated": reg, "capital": cap,
                            "max": H.max_price(prof, cash, reg, cap, float(f["existing_annual_krw"]))})
        return {"profile": prof, "funds": f, "cash": round(cash), "regions": regions,
                "products": {k: {"name": v["name"], "rate": v["rate"], "years": v["years"], "desc": v["desc"]}
                             for k, v in H.PRODUCTS.items()},
                "rules_note": H.RULES_NOTE, "mock": self.rt.settings.mock,
                "key_set": bool(self.rt.settings.molit_service_key.get_secret_value())}

    async def home_search(self, lawd_cd: str) -> dict:
        from msa.wealth import home as H

        s = await self.home_summary()
        prof, cash = s["profile"], float(s["cash"])
        ex = float(s["funds"]["existing_annual_krw"])
        r = next((x for x in s["regions"] if x["lawd_cd"] == lawd_cd), None)
        reg = r["regulated"] if r else H.is_regulated(lawd_cd)
        cap = H.is_capital_area(lawd_cd)
        c = self.molit()
        try:
            deals = await H.region_deals(c, lawd_cd, int(prof.get("months") or 6))
        finally:
            await c.aclose()
        rows = []
        lo, hi = float(prof.get("min_area") or 0), float(prof.get("max_area") or 0)
        for g in H.group_complexes(deals):
            if (lo and g["area"] < lo) or (hi and g["area"] > hi):
                continue
            pl = H.plan(g["median"], g["area"], prof, cash, reg, cap, ex)
            b = pl["best"]
            rows.append({**g, "ok": pl["ok"], "short": b["short"] if b else None, "need_cash": b["need_cash"] if b else None,
                         "loan": b["amount"] if b else 0, "monthly": b["monthly"] if b else 0,
                         "product": b["name"] if b else None, "costs": pl["costs"]["total"]})
        rows.sort(key=lambda x: (not x["ok"], -x["median"] if x["ok"] else (x["short"] or 9e18)))
        return {"lawd_cd": lawd_cd, "name": R.regions().get(lawd_cd, lawd_cd), "regulated": reg, "capital": cap,
                "months": int(prof.get("months") or 6), "deals": len(deals), "rows": rows[:600],
                "ok_count": sum(1 for x in rows if x["ok"]), "total": len(rows), "cash": round(cash),
                "max": r["max"] if r else None}

    # ---- 근처 아파트 추천 -----------------------------------------------------------
    def nearby_state(self) -> dict:
        return {**self._nearby, "last": self.store.get_kv("home_nearby")}

    async def nearby_start(self, query: str, radius: float, months: int) -> dict:
        if self._nearby["running"]:
            return self.nearby_state()
        s = self.rt.settings
        if not s.mock and not s.molit_service_key.get_secret_value():
            raise R.MolitError("연동 설정에서 공공데이터포털 서비스키를 먼저 저장하세요.")
        self._nearby = {"running": True, "progress": "시작하는 중", "error": None, "query": query}
        self._nearby_task = asyncio.create_task(self._nearby_run(query, radius, months))
        return self.nearby_state()

    async def _nearby_run(self, query: str, radius: float, months: int) -> None:
        from msa.wealth import nearby as N

        def prog(msg: str) -> None:
            self._nearby["progress"] = msg

        c = geo = None
        try:
            summ = await self.home_summary()
            prof = summ["profile"]
            reg = {r["lawd_cd"]: r["regulated"] for r in summ["regions"]}
            c = self.molit()
            geo = N.Geocoder(self.store, mock=self.rt.settings.mock)
            res = await N.search(c, geo, query, radius, months, prof, float(summ["cash"]),
                                 float(summ["funds"]["existing_annual_krw"]), prog, reg)
            self.store.set_kv("home_nearby", res)
            self._nearby = {"running": False, "progress": "", "error": None}
        except Exception as e:  # noqa: BLE001
            log.warning("nearby search failed: %s", e)
            self._nearby = {"running": False, "progress": "", "error": str(e)[:400]}
        finally:
            if c is not None:
                await c.aclose()
            if geo is not None:
                await geo.aclose()

    def home_listings_raw(self) -> list[dict]:
        return self.store.get_kv("home_listings") or []

    def home_listing_add(self, item: dict) -> dict:
        xs = self.home_listings_raw()
        item = {**item, "id": max((x["id"] for x in xs), default=0) + 1, "created_at": date.today().isoformat()}
        self.store.set_kv("home_listings", xs + [item])
        return item

    def home_listing_delete(self, id_: int) -> bool:
        xs = self.home_listings_raw()
        ys = [x for x in xs if x["id"] != id_]
        self.store.set_kv("home_listings", ys)
        return len(ys) != len(xs)

    async def home_listings(self) -> dict:
        from msa.wealth import home as H

        s = await self.home_summary()
        prof, cash, ex = s["profile"], float(s["cash"]), float(s["funds"]["existing_annual_krw"])
        out = []
        c = self.molit()
        try:
            for x in self.home_listings_raw():
                cd = x["lawd_cd"]
                reg, cap = H.is_regulated(cd), H.is_capital_area(cd)
                try:
                    cmp_ = H.compare_listing(x, await H.region_deals(c, cd, 12))
                    err = None
                except Exception as e:  # noqa: BLE001
                    cmp_, err = {"deals": [], "median": None, "premium": None, "high": None, "count": 0}, str(e)[:200]
                pl = H.plan(float(x["ask_price"]), float(x["area"]), prof, cash, reg, cap, ex)
                out.append({**x, "region": R.regions().get(cd, cd), "compare": cmp_, "plan": pl, "error": err})
        finally:
            await c.aclose()
        return {"listings": out, "cash": round(cash)}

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
