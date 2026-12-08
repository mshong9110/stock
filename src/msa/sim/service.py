"""백테스트와 모의투자.

모의투자는 '오늘 만든 가상 계좌'입니다. 만든 날 이후의 실제 시세로만 같은 엔진을 돌리므로,
전략을 미리 알고 고를 수 없는 진짜 사후 검증이 됩니다. 계좌에는 만든 날과 전략 버전만 저장하고,
평가금액은 쌓인 시세로 매번 다시 계산합니다 (같은 데이터면 항상 같은 결과).
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from msa.sim import ai as AI
from msa.sim import engine as E
from msa.sim import formula as FM
from msa.sim.metrics import summarize
from msa.sim.prices import PriceStore, PriceUpdater
from msa.sim.strategies import BY_KEY, GROUPS, STRATEGIES
from msa.sim.universe import ASSETS, BENCH_KR, BENCH_US, BY_SYMBOL, FX, name_of

CAPITAL = 10_000_000.0  # 전략마다 가상 원금 1,000만 원
WARMUP_DAYS = 420  # 1년 모멘텀·200일선 계산용 앞선 기간
MIN_START_YEAR = 2009


class NotReady(Exception):
    pass


def _named(w: dict[str, float]) -> list[dict]:
    return [{"symbol": k, "name": name_of(k), "market": BY_SYMBOL[k].market if k in BY_SYMBOL else None,
             "weight": round(v, 4)} for k, v in sorted(w.items(), key=lambda x: -x[1])]


def _thin(dates: list[date], vals: list[float], step: int = 5) -> tuple[list[str], list[float]]:
    idx = list(range(0, len(dates), step))
    if idx and idx[-1] != len(dates) - 1:
        idx.append(len(dates) - 1)
    return [dates[i].isoformat() for i in idx], [round(vals[i]) for i in idx]


class SimService:
    def __init__(self, db_path: Path, client_getter: Callable[[], Any], fx_now=None, mock: bool = False):
        self.store = PriceStore(db_path)
        self.updater = PriceUpdater(self.store, client_getter, fx_now, mock)
        self.mock = mock
        self._cache: dict[tuple, dict] = {}
        self._fcache: dict[tuple, dict] = {}
        self.opt_status: dict[str, Any] = {"running": False, "done": 0, "total": 0, "error": None, "finished_at": None}

    # ---- 데이터 -----------------------------------------------------------
    def data_status(self) -> dict:
        info = self.store.summary()
        have = [s for s in (a.symbol for a in ASSETS) if s in info]
        ready = all(s in info for s in (BENCH_US, BENCH_KR, FX))
        lasts = [info[s]["last"] for s in have]
        return {
            "ready": ready,
            "stale": self.updater.is_stale(),
            "symbols": len(have), "total": len(ASSETS),
            "first": info.get(BENCH_US, {}).get("first"),
            "last": max(lasts) if lasts else None,
            "missing": [s for s in (a.symbol for a in ASSETS) if s not in info],
            "update": self.updater.status,
            "mock": self.mock,
        }

    def _stamp(self) -> tuple:
        info = self.store.summary()
        return (len(info), max((v["updated_at"] or 0 for v in info.values()), default=0))

    def _panel(self, warm_from: date) -> E.Panel:
        syms = [a.symbol for a in ASSETS]
        raw = self.store.load(syms, since=warm_from)
        fx = self.store.load([FX], since=warm_from - timedelta(days=30))[FX]
        if not raw.get(BENCH_US) or not raw.get(BENCH_KR) or not fx:
            raise NotReady("과거 시세가 아직 없습니다. '과거 시세 받기'를 먼저 눌러 주세요.")
        return E.build_panel({k: v for k, v in raw.items() if v}, fx, warm_from)

    # ---- 백테스트 ---------------------------------------------------------
    def backtest(self, start_year: int) -> dict:
        key = (start_year, self._stamp())
        if key not in self._cache:
            self._cache = {key: self._backtest(start_year)}
        return self._cache[key]

    def _backtest(self, start_year: int) -> dict:
        start = date(max(start_year, MIN_START_YEAR), 1, 1)
        p = self._panel(start - timedelta(days=WARMUP_DAYS))
        i0 = p.index_on_or_after(start)
        if i0 is None or len(p.dates) - i0 < 60:
            raise NotReady(f"{start.year}년 이후 데이터가 부족합니다.")
        runs = {s.key: E.run(p, s, i0, CAPITAL) for s in STRATEGIES}
        dates = runs["bh_spy"].dates
        benches = {"spy": runs["bh_spy"].equity, "kospi": runs["bh_kospi"].equity}
        out = []
        for s in STRATEGIES:
            r = runs[s.key]
            m = summarize(r.dates, r.equity, benches)
            xs, ys = _thin(r.dates, r.equity)
            out.append({
                "key": s.key, "name": s.name, "desc": s.desc, "group": s.group, "source": s.source,
                "schedule": s.schedule, "metrics": m, "exposure": round(r.exposure, 3),
                "trades": len(r.trades), "costs": round(r.costs),
                "turnover_per_year": r.turnover / CAPITAL / max((dates[-1] - dates[0]).days / 365.25, 1e-9),
                "series": ys,
                "target": _named(r.target), "target_date": r.target_date.isoformat() if r.target_date else None,
                "pending": r.pending, "weights": _named(r.weights),
            })
        xs, _ = _thin(dates, runs["bh_spy"].equity)
        late = [{"symbol": a.symbol, "name": a.name, "since": p.dates[p.first[a.symbol]].isoformat()}
                for a in ASSETS if a.symbol in p.first and p.first[a.symbol] > i0]
        return {
            "start": dates[0].isoformat(), "end": dates[-1].isoformat(), "capital": CAPITAL,
            "dates": xs, "strategies": out, "late_listed": late,
            "missing": [a.symbol for a in ASSETS if a.symbol not in p.first],
            "costs": E.COSTS, "mock": self.mock, "groups": GROUPS,
        }

    # ---- 수식 전략 (최적화 실험) -------------------------------------------
    def _opt_key(self, p: E.Panel) -> tuple[str, list[int]]:
        last = p.dates[-1].year
        years = list(range(FM.FIRST_TEST_YEAR, last + 1))
        return f"v{FM.VERSION}:{last}:{'mock' if self.mock else 'real'}", years

    def formula_fit(self, n_random: int | None = None, n_local: int | None = None) -> None:
        """연도별 계수 맞추기 (오래 걸림, 스레드에서 실행). 계수는 해가 바뀔 때만 달라집니다."""
        n_random = n_random or FM.N_RANDOM
        n_local = n_local or FM.N_LOCAL
        st = self.opt_status
        st.update(running=True, done=0, total=len(FM.ALL_KEYS), error=None, finished_at=None)
        try:
            p = self._panel(date(2007, 1, 1))
            k, years = self._opt_key(p)

            def prog(d, t):
                st.update(done=d, total=t)

            params = FM.fit_all(p, years, prog, n_random, n_local)
            self.store.opt_save(k, {"years": years, "params": params, "n_random": n_random, "n_local": n_local})
            self._fcache.clear()
        except Exception as e:  # noqa: BLE001
            st["error"] = str(e) or type(e).__name__
        finally:
            st.update(running=False, finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"))

    def formula(self) -> dict:
        p = self._panel(date(2007, 1, 1))
        k, years = self._opt_key(p)
        saved = self.store.opt_get(k)
        if not saved:
            return {"ready": False, "status": self.opt_status, "total": len(FM.ALL_KEYS)}
        ck = (k, self._stamp())
        if ck not in self._fcache:
            self._fcache = {ck: self._formula(p, saved)}
        return {**self._fcache[ck], "status": self.opt_status}

    def _formula(self, p: E.Panel, saved: dict) -> dict:
        lab = FM.Lab(p)
        i0 = lab.idx(date(FM.FIRST_TEST_YEAR, 1, 1))
        spy = E.run(p, BY_KEY["bh_spy"], i0, CAPITAL)
        kospi = E.run(p, BY_KEY["bh_kospi"], i0, CAPITAL)
        benches = {"spy": spy.equity, "kospi": kospi.equity}
        preps: dict[str, FM.Prepared] = {}
        out = []
        for f, o in FM.ALL_KEYS:
            key = FM.strategy_key(f.key, o)
            params = saved["params"].get(key)
            if not params:
                continue
            pr = preps.setdefault(f.key, FM.Prepared(lab, f))
            name = f"{f.name} · {FM.OBJECTIVES[o]}"
            wf = E.run(p, FM.as_strategy(key, name, f.desc, pr.syms, FM.schedule_weights(pr, params)), i0, CAPITAL)
            hs = E.run(p, FM.as_strategy(key, name, f.desc, pr.syms, FM.schedule_weights(pr, params, True)), i0, CAPITAL)
            m = summarize(wf.dates, wf.equity, benches)
            mh = summarize(hs.dates, hs.equity, benches)
            last = params[max(params, key=int)]
            _, ys = _thin(wf.dates, wf.equity)
            _, yh = _thin(hs.dates, hs.equity)
            out.append({
                "key": key, "family": f.key, "family_name": f.name, "objective": o, "objective_name": FM.OBJECTIVES[o],
                "name": name, "desc": f.desc, "kind": f.kind, "features": [FM.FEATURES[x] for x in f.feats],
                "metrics": m, "hindsight": {k2: mh.get(k2) for k2 in ("cagr", "mdd", "sharpe", "final")},
                "trades": len(wf.trades), "costs": round(wf.costs), "exposure": round(wf.exposure, 3),
                "series": ys, "series_hindsight": yh, "stability": FM.stability(params),
                "target": _named(wf.target),
                "target_date": wf.target_date.isoformat() if wf.target_date else None, "pending": wf.pending,
                "equation": FM.equation(f, last),
                "history": [{"year": int(y), "equation": FM.equation(f, params[y])} for y in sorted(params, key=int)],
            })
        xs, _ = _thin(spy.dates, spy.equity)
        bm = {"spy": summarize(spy.dates, spy.equity, {}), "kospi": summarize(kospi.dates, kospi.equity, {})}
        return {
            "ready": True, "start": spy.dates[0].isoformat(), "end": spy.dates[-1].isoformat(),
            "train_start": FM.TRAIN_START.isoformat(), "fitted_at": saved.get("created_at"),
            "dates": xs, "strategies": out, "objectives": FM.OBJECTIVES,
            "families": [{"key": f.key, "name": f.name, "desc": f.desc} for f in FM.FAMILIES],
            "features": FM.FEATURES,
            "bench": {"spy": {"name": "S&P 500 보유", "series": _thin(spy.dates, spy.equity)[1], "metrics": bm["spy"]},
                      "kospi": {"name": "KODEX 200 보유", "series": _thin(kospi.dates, kospi.equity)[1], "metrics": bm["kospi"]}},
            "search": {"n_random": saved.get("n_random"), "n_local": saved.get("n_local")},
        }

    # ---- AI 추천 (모의투자 전용) --------------------------------------------
    def _strategy(self, key: str) -> E.Strategy | None:
        if key == AI.AI_KEY:
            return AI.strategy(self.store.ai_list())
        return BY_KEY.get(key)

    def ai_status(self) -> dict:
        ds = self.store.ai_list()
        has_acct = any(a["strategy"] == AI.AI_KEY for a in self.store.paper_list())
        try:
            p = self._panel(date.today() - timedelta(days=WARMUP_DAYS))
            due = AI.is_due(p, ds)
        except NotReady:
            due = False
        return {"decisions": ds[::-1][:24], "due": due and has_acct, "has_account": has_acct}

    async def ai_decide(self, client, model: str, force: bool = False) -> dict:
        """다음 판단을 받아 저장합니다. 처음이면 마지막 거래일, 이후엔 지난 달 말 종가 기준."""
        ds = self.store.ai_list()
        p = self._panel(date.today() - timedelta(days=WARMUP_DAYS))
        if not force and ds and not AI.is_due(p, ds):
            return {"skipped": True, "decision": ds[-1]}
        me = AI.last_month_end(p)
        d = p.dates[-1] if not ds or force or me is None else me
        out = await AI.decide(client, model, AI.snapshot(p, p.dates.index(d)))
        self.store.ai_save(d, out.pop("model"), out)
        self._cache.clear()
        return {"skipped": False, "decision": self.store.ai_list()[-1]}

    # ---- 모의투자 ---------------------------------------------------------
    def paper_create(self, keys: list[str], today: date | None = None) -> list[int]:
        today = today or date.today()
        bad = [k for k in keys if k not in BY_KEY and k != AI.AI_KEY]
        if bad or not keys:
            raise ValueError("알 수 없는 전략: " + ", ".join(bad) if bad else "전략을 하나 이상 고르세요.")
        # 같은 날 같은 전략은 한 번만
        have = {(a["strategy"], a["start"]) for a in self.store.paper_list()}
        keys = [k for k in dict.fromkeys(keys) if (k, today.isoformat()) not in have]
        return [self.store.paper_add(k, today, CAPITAL, self._strategy(k).version) for k in keys]

    def paper_delete(self, id_: int) -> bool:
        return self.store.paper_delete(id_)

    def paper(self) -> dict:
        accts = self.store.paper_list()
        if not accts:
            return {"accounts": []}
        starts = [date.fromisoformat(a["start"]) for a in accts]
        try:
            p = self._panel(min(starts) - timedelta(days=WARMUP_DAYS))
        except NotReady as e:
            return {"accounts": [{**a, "status": "waiting", "note": str(e)} for a in accts]}
        out = []
        bench_cache: dict[int, dict[str, E.Result]] = {}
        for a, st in zip(accts, starts):
            s = self._strategy(a["strategy"])
            base = {**a, "name": s.name if s else a["strategy"], "desc": s.desc if s else "",
                    "group": s.group if s else None}
            i0 = p.index_on_or_after(st)
            if s is None:
                out.append({**base, "status": "unknown", "note": "지금은 없는 전략입니다."})
                continue
            if i0 is None:
                out.append({**base, "status": "waiting",
                            "note": "시작일 이후 시세가 아직 없습니다. 장이 열리고 시세를 받으면 시작합니다."})
                continue
            r = E.run(p, s, i0, a["capital"])
            if i0 not in bench_cache:
                bench_cache[i0] = {k: E.run(p, BY_KEY[k], i0, a["capital"]) for k in ("bh_spy", "bh_kospi")}
            b = bench_cache[i0]
            xs, ys = _thin(r.dates, r.equity, 1)
            out.append({
                **base, "status": "running" if len(r.dates) > 1 else "started",
                "days": len(r.dates), "as_of": r.dates[-1].isoformat(),
                "value": round(r.equity[-1]), "return": r.equity[-1] / a["capital"] - 1,
                "spy_return": b["bh_spy"].equity[-1] / a["capital"] - 1,
                "kospi_return": b["bh_kospi"].equity[-1] / a["capital"] - 1,
                "weights": _named(r.weights), "target": _named(r.target),
                "target_date": r.target_date.isoformat() if r.target_date else None, "pending": r.pending,
                "trades": r.trades[-12:], "costs": round(r.costs),
                "dates": xs, "series": ys,
                "outdated": a["version"] != s.version,
            })
        return {"accounts": out}
