"""수식 전략: 여러 지표를 변수로 둔 방정식의 값으로 사고팔고, 계수는 목적함수를 최대화하도록 맞춥니다.

    점수(t) = w1·지표1(t) + w2·지표2(t) + … + b

- 방정식 꼴 10가지 × 목적함수 5가지 = 전략 50개.
- 계수 맞추기(최적화)는 무작위 탐색 + 주변 탐색입니다. 빠른 계산기(numpy)로 수만 번 시험합니다.
- 과거에 맞춘 계수는 과거에서 좋아 보일 수밖에 없어서, 두 가지로 나눠 봅니다.
  1) 사후 적합: 지금까지 데이터 전체로 맞춘 계수를 과거에 적용 (미래를 아는 상태. 부풀려진 값)
  2) 워크포워드: 매년 1월, 그 전 해까지의 데이터로만 계수를 다시 맞추고 그해에만 적용 (실제로 할 수 있었던 값)
  두 값의 차이가 '과거에 맞춘 착시'의 크기입니다.
- 최종 숫자는 다른 전략과 같은 엔진(다음 거래일 시가 체결, 비용, 환율)으로 계산합니다.
- 지표는 원화 환산 종가로 그날까지만 써서 계산합니다 (미래 값 없음). 고정된 척도로 나눠 크기를 맞춥니다.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass
from datetime import date
from typing import Callable

import numpy as np

from msa.sim import engine as E
from msa.sim.universe import BY_SYMBOL

VERSION = "1"
TRAIN_START = date(2008, 2, 1)  # 12개월 지표가 처음 나오는 시점 (2007년 1월 데이터부터)
FIRST_TEST_YEAR = 2014  # 첫 워크포워드 시험 연도 (학습 약 6년)
N_RANDOM = 160
N_LOCAL = 80
TOP_KEEP = 4

# ---- 지표 (변수) ------------------------------------------------------------------
FEATURES: dict[str, str] = {
    "m21": "1개월 수익률", "m63": "3개월 수익률", "m126": "6개월 수익률", "m252": "12개월 수익률",
    "g50": "50일선 괴리", "g200": "200일선 괴리", "rsi14": "RSI(14)", "rsi2": "RSI(2)",
    "bbp": "볼린저 위치", "macd": "MACD", "vol20": "20일 변동성", "vol60": "60일 변동성", "dd252": "52주 고점 대비",
}
ALL = list(FEATURES)

OBJECTIVES: dict[str, str] = {
    "cagr": "연평균 수익률 최대",
    "sharpe": "샤프 최대",
    "sortino": "소르티노 최대",
    "calmar": "수익÷최대낙폭 최대",
    "ret_dd": "수익 − 낙폭 절반 최대",
}


@dataclass(frozen=True)
class Family:
    key: str
    name: str
    kind: str  # timing | size | rank
    assets: tuple[str, ...]
    safe: str
    feats: tuple[str, ...]
    desc: str


US_SECTORS = ("XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "XLB")
MULTI = ("SPY", "QQQ", "EFA", "EEM", "069500", "TLT", "IEF", "GLD", "VNQ", "DBC")
RANK6 = ("m21", "m63", "m126", "m252", "vol60", "g200")

FAMILIES: list[Family] = [
    Family("spy_mom", "S&P 500 타이밍 · 모멘텀", "timing", ("SPY",), "IEF", ("m21", "m63", "m126", "m252"),
           "점수가 기준을 넘으면 S&P 500, 아래로 내려가면 미 국채 7-10년. 매일 판단"),
    Family("spy_trend", "S&P 500 타이밍 · 추세", "timing", ("SPY",), "IEF", ("g50", "g200", "macd", "dd252"),
           "이동평균 괴리·MACD·고점 대비로 S&P 500 ↔ 국채. 매일 판단"),
    Family("spy_osc", "S&P 500 타이밍 · 과매수/과매도", "timing", ("SPY",), "IEF", ("rsi2", "rsi14", "bbp", "m21"),
           "RSI·볼린저 위치 같은 단기 지표로 S&P 500 ↔ 국채. 매일 판단"),
    Family("spy_all", "S&P 500 타이밍 · 지표 13개", "timing", ("SPY",), "IEF", tuple(ALL),
           "지표 13개를 모두 변수로. 변수가 많을수록 과거에 맞추기 쉬움"),
    Family("qqq_all", "나스닥 100 타이밍 · 지표 13개", "timing", ("QQQ",), "IEF", tuple(ALL),
           "나스닥 100 ↔ 미 국채 7-10년. 매일 판단"),
    Family("kospi_all", "KODEX 200 타이밍 · 지표 13개", "timing", ("069500",), "114260", tuple(ALL),
           "KODEX 200 ↔ 국고채 3년. 매일 판단"),
    Family("spy_size", "S&P 500 비중 조절", "size", ("SPY",), "IEF", ("m252", "g200", "vol20", "rsi14"),
           "점수에 따라 S&P 500 비중을 0~100% 사이로 (10% 단위, 주 1회). 나머지는 국채"),
    Family("sector_rank", "미국 업종 순위", "rank", US_SECTORS, "IEF", RANK6,
           "미국 업종 ETF 9개를 점수로 줄 세워 상위 N개. 점수가 기준 미만이면 그 자리는 국채. 월 1회"),
    Family("pick_rank", "추천 후보 ETF 순위", "rank", (), "IEF", ("m63", "m126", "m252", "vol60", "g200", "dd252"),
           "추천 후보 주식형 ETF(국내·미국·해외)를 점수로 줄 세워 상위 N개. 월 1회"),
    Family("multi_rank", "자산군 순위", "rank", MULTI, "BIL", RANK6,
           "주식·채권·금·리츠·원자재 10개를 점수로 줄 세워 상위 N개, 기준 미만이면 단기국채. 월 1회"),
]


def _pick_assets() -> tuple[str, ...]:
    from msa.sim.universe import ASSETS

    return tuple(a.symbol for a in ASSETS if a.pick and a.kind == "equity")


def family_assets(f: Family) -> tuple[str, ...]:
    return f.assets or _pick_assets()


def strategy_key(fam: str, obj: str) -> str:
    return f"fx_{fam}_{obj}"


ALL_KEYS = [(f, o) for f in FAMILIES for o in OBJECTIVES]


# ---- 지표 계산 (numpy, 그날까지의 값만) -------------------------------------------------
def _shift(a: np.ndarray, n: int) -> np.ndarray:
    out = np.full_like(a, np.nan)
    out[n:] = a[:-n]
    return out


def _roll(a: np.ndarray, n: int, fn) -> np.ndarray:
    out = np.full_like(a, np.nan)
    if len(a) >= n:
        out[n - 1:] = fn(np.lib.stride_tricks.sliding_window_view(a, n), axis=-1)
    return out


def _ema(a: np.ndarray, n: int) -> np.ndarray:
    out = np.full_like(a, np.nan)
    k = 2 / (n + 1)
    prev = math.nan
    for i, x in enumerate(a):
        if math.isnan(x):
            continue
        prev = x if math.isnan(prev) else prev + k * (x - prev)
        out[i] = prev
    return out


def _rsi(c: np.ndarray, n: int) -> np.ndarray:
    d = np.diff(c, prepend=np.nan)
    up = _roll(np.where(d > 0, d, 0.0), n, np.mean)
    dn = _roll(np.where(d < 0, -d, 0.0), n, np.mean)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(dn == 0, 100.0, 100 - 100 / (1 + up / dn))
    r[np.isnan(d) | np.isnan(up)] = np.nan
    return r


def features_of(c: np.ndarray) -> dict[str, np.ndarray]:
    """종가 배열(원화, 상장 전 nan) → 크기를 맞춘 지표. 대략 -1~1, ±3에서 자름."""
    with np.errstate(divide="ignore", invalid="ignore"):
        lr = np.diff(np.log(c), prepend=np.nan)
        s20, s50, s200 = _roll(c, 20, np.mean), _roll(c, 50, np.mean), _roll(c, 200, np.mean)
        sd20 = _roll(c, 20, np.std)
        f = {
            "m21": (c / _shift(c, 21) - 1) / 0.06,
            "m63": (c / _shift(c, 63) - 1) / 0.10,
            "m126": (c / _shift(c, 126) - 1) / 0.15,
            "m252": (c / _shift(c, 252) - 1) / 0.22,
            "g50": (c / s50 - 1) / 0.05,
            "g200": (c / s200 - 1) / 0.10,
            "rsi14": (_rsi(c, 14) - 50) / 20,
            "rsi2": (_rsi(c, 2) - 50) / 35,
            "bbp": (c - s20) / (2 * sd20),
            "macd": (_ema(c, 12) - _ema(c, 26)) / c / 0.015,
            "vol20": (_roll(lr, 20, np.std) * math.sqrt(252) - 0.18) / 0.08,
            "vol60": (_roll(lr, 60, np.std) * math.sqrt(252) - 0.18) / 0.08,
            "dd252": (c / _roll(c, 252, np.max) - 1 + 0.08) / 0.08,
        }
    return {k: np.clip(np.where(np.isfinite(v), v, np.nan), -3, 3) for k, v in f.items()}


# ---- 빠른 계산기 ------------------------------------------------------------------
class Lab:
    """한 Panel 위에서 방정식의 비중 행렬을 빠르게 만들고 성과를 계산합니다."""

    def __init__(self, p: E.Panel):
        self.p = p
        self.T = len(p.dates)
        self.dates = p.dates
        self._feat: dict[str, dict[str, np.ndarray]] = {}
        self._fill: dict[str, np.ndarray] = {}
        me = np.zeros(self.T, bool)
        for i in range(self.T - 1):
            me[i] = p.dates[i + 1].month != p.dates[i].month
        self.month_end = me
        self.ppy = 252.0

    def has(self, sym: str) -> bool:
        return sym in self.p.first

    def close(self, sym: str) -> np.ndarray:
        return np.array([x if x is not None else np.nan for x in self.p.close[sym]], float)

    def feats(self, sym: str) -> dict[str, np.ndarray]:
        if sym not in self._feat:
            self._feat[sym] = features_of(self.close(sym))
        return self._feat[sym]

    def fill(self, sym: str) -> np.ndarray:
        """체결가: 그날 시가, 휴장이면 전날 종가 (엔진과 같은 규칙)."""
        if sym not in self._fill:
            c = self.close(sym)
            o = np.array([x if x is not None else np.nan for x in self.p.open_[sym]], float)
            prev = np.concatenate([[np.nan], c[:-1]])
            self._fill[sym] = np.where(np.isfinite(o), o, prev)
        return self._fill[sym]

    def idx(self, d: date) -> int:
        i = self.p.index_on_or_after(d)
        return self.T if i is None else i


class Prepared:
    """한 방정식 꼴에 필요한 배열을 미리 만들어 둡니다."""

    def __init__(self, lab: Lab, fam: Family):
        self.lab, self.fam = lab, fam
        syms = [s for s in family_assets(fam) if lab.has(s)]
        self.syms = syms + [fam.safe]  # 마지막 열 = 안전자산
        T, K = lab.T, len(fam.feats)
        X = np.full((T, len(syms), K), np.nan)
        for j, s in enumerate(syms):
            f = lab.feats(s)
            for k, name in enumerate(fam.feats):
                X[:, j, k] = f[name]
        self.X = X
        ok = np.isfinite(X).all(axis=2)
        for j, s in enumerate(syms):  # 상장 1년 뒤부터 후보
            first = lab.p.first[s]
            ok[: first + 260, j] = False
        self.ok = ok
        # 결정일 t 의 비중이 버는 수익: t+1 체결가 → t+2 체결가
        F = np.stack([lab.fill(s) for s in self.syms], axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            r = F[2:] / F[1:-1] - 1
        R = np.zeros((T, len(self.syms)))
        R[: T - 2] = np.where(np.isfinite(r), r, 0.0)
        self.R = R
        self.cost = np.array([E.COSTS[BY_SYMBOL[s].market] for s in self.syms])
        self.me_idx = np.flatnonzero(lab.month_end)

    # ---- 계수 → 비중 행렬 (T × 종목) ----
    def weights(self, prm: dict) -> np.ndarray:
        fam, T = self.fam, self.lab.T
        w = np.asarray(prm["w"], float)
        W = np.zeros((T, len(self.syms)))
        if fam.kind in ("timing", "size"):
            s = self.X[:, 0, :] @ w + prm["b"]
            s[~self.ok[:, 0]] = np.nan
            if fam.kind == "timing":
                h = prm["h"]
                st = np.full(T, np.nan)
                st[s > h] = 1.0
                st[s < -h] = 0.0
                st[np.isnan(s)] = 0.0
                ix = np.where(np.isfinite(st), np.arange(T), 0)
                np.maximum.accumulate(ix, out=ix)
                st = st[ix]
                st[np.isnan(st)] = 0.0
                pos = st
            else:
                d = np.clip(np.round((0.5 + 0.5 * s) * 10) / 10, 0, 1)
                d[np.isnan(d)] = 0.0
                ix = (np.arange(T) // 5) * 5  # 주 1회(5거래일마다) 조정
                pos = d[ix]
            W[:, 0] = pos
            W[:, -1] = 1 - pos
            return W
        # rank: 월말마다 점수 상위 N
        m = self.me_idx
        S = self.X[m] @ w  # (월 수, 종목)
        S[~self.ok[m]] = -np.inf
        n = int(prm["n"])
        order = np.argsort(-S, axis=1)[:, :n]
        top = np.take_along_axis(S, order, axis=1)
        keep = np.isfinite(top)
        if prm.get("thr") is not None:
            keep &= top > prm["thr"]
        Wm = np.zeros((len(m), len(self.syms)))
        rows = np.repeat(np.arange(len(m)), order.shape[1])  # 후보가 N 보다 적으면 빈자리는 안전자산
        np.add.at(Wm, (rows[keep.ravel()], order.ravel()[keep.ravel()]), 1.0 / n)
        Wm[:, -1] += 1 - Wm[:, :-1].sum(axis=1)
        ix = np.searchsorted(m, np.arange(T), side="right") - 1
        W[ix >= 0] = Wm[ix[ix >= 0]]
        return W

    def port(self, W: np.ndarray) -> np.ndarray:
        dW = np.abs(np.diff(W, axis=0, prepend=np.zeros((1, W.shape[1]))))
        return (W * self.R).sum(axis=1) - dW @ self.cost

    def score(self, prm: dict, a: int, b: int, obj: str) -> float:
        r = self.port(self.weights(prm))[a: max(a + 2, b - 2)]
        return objective(r, self.lab.dates[a], self.lab.dates[min(b, self.lab.T) - 1], obj)


def objective(r: np.ndarray, d0: date, d1: date, obj: str) -> float:
    if len(r) < 20:
        return -1e9
    eq = np.cumprod(1 + r)
    yrs = max((d1 - d0).days / 365.25, 1e-6)
    cagr = eq[-1] ** (1 / yrs) - 1 if eq[-1] > 0 else -1.0
    mdd = float(np.min(eq / np.maximum.accumulate(eq) - 1))
    sd = r.std()
    if obj == "cagr":
        return cagr
    if obj == "sharpe":
        return r.mean() / sd * math.sqrt(252) if sd > 0 else 0.0
    if obj == "sortino":
        dn = math.sqrt(float(np.mean(np.minimum(r, 0) ** 2)))
        return r.mean() / dn * math.sqrt(252) if dn > 0 else 0.0
    if obj == "calmar":
        return cagr / max(-mdd, 0.02)
    if obj == "ret_dd":
        return cagr + 0.5 * mdd
    raise ValueError(obj)


# ---- 최적화 ------------------------------------------------------------------
def _rand(rng: np.random.Generator, fam: Family) -> dict:
    K = len(fam.feats)
    w = rng.uniform(-1, 1, K) * (rng.random(K) > 0.3)
    prm: dict = {"w": w.tolist(), "b": float(rng.uniform(-0.5, 0.5))}
    if fam.kind == "timing":
        prm["h"] = float(rng.uniform(0, 0.6))
    if fam.kind == "rank":
        prm = {"w": w.tolist(), "n": int(rng.integers(1, 6)),
               "thr": None if rng.random() < 0.3 else float(rng.uniform(-1, 1))}
    return prm


def _nudge(rng: np.random.Generator, fam: Family, prm: dict) -> dict:
    out = dict(prm)
    out["w"] = np.clip(np.asarray(prm["w"]) + rng.normal(0, 0.25, len(prm["w"])), -1.5, 1.5).tolist()
    if "b" in prm:
        out["b"] = float(np.clip(prm["b"] + rng.normal(0, 0.15), -1, 1))
    if "h" in prm:
        out["h"] = float(np.clip(prm["h"] + rng.normal(0, 0.1), 0, 1))
    if fam.kind == "rank":
        if rng.random() < 0.25:
            out["n"] = int(np.clip(prm["n"] + rng.choice([-1, 1]), 1, 5))
        if prm.get("thr") is not None:
            out["thr"] = float(np.clip(prm["thr"] + rng.normal(0, 0.2), -2, 2))
    return out


def optimize(pr: Prepared, obj: str, a: int, b: int, seed: int,
             n_random: int = N_RANDOM, n_local: int = N_LOCAL) -> tuple[dict, float]:
    rng = np.random.default_rng(seed)
    pool = []
    for _ in range(n_random):
        prm = _rand(rng, pr.fam)
        pool.append((pr.score(prm, a, b, obj), prm))
    pool.sort(key=lambda x: -x[0])
    best = pool[:TOP_KEEP]
    for _ in range(n_local):
        parent = best[int(rng.integers(len(best)))][1]
        prm = _nudge(rng, pr.fam, parent)
        sc = pr.score(prm, a, b, obj)
        if sc > best[-1][0]:
            best[-1] = (sc, prm)
            best.sort(key=lambda x: -x[0])
    return best[0][1], best[0][0]


def _seed(*parts) -> int:
    return zlib.crc32("|".join(map(str, parts)).encode())


def fit_all(p: E.Panel, years: list[int], progress: Callable[[int, int], None] | None = None,
            n_random: int = N_RANDOM, n_local: int = N_LOCAL, only: list[tuple[str, str]] | None = None) -> dict:
    """연도별 계수: 그해 1월 1일 전까지의 데이터로만 맞춥니다. 반환: {전략키: {연도: 계수}}."""
    lab = Lab(p)
    a = lab.idx(TRAIN_START)
    todo = [(f, o) for f, o in ALL_KEYS if only is None or (f.key, o) in only]
    total, done = len(todo) * len(years), 0
    out: dict[str, dict] = {}
    preps: dict[str, Prepared] = {}
    for f, o in todo:
        pr = preps.setdefault(f.key, Prepared(lab, f))
        res = {}
        for y in years:
            b = lab.idx(date(y, 1, 1))
            prm, sc = optimize(pr, o, a, b, _seed(VERSION, f.key, o, y), n_random, n_local)
            res[str(y)] = {**prm, "fit": round(float(sc), 4)}
            done += 1
            if progress:
                progress(done, total)
        out[strategy_key(f.key, o)] = res
    return out


# ---- 엔진에 넣을 전략 -----------------------------------------------------------------
def by_key(key: str) -> tuple[Family, str]:
    for f, o in ALL_KEYS:
        if strategy_key(f.key, o) == key:
            return f, o
    raise KeyError(key)


def schedule_weights(pr: Prepared, params: dict[str, dict], hindsight: bool = False) -> np.ndarray:
    """연도별 계수로 날짜별 비중. hindsight 면 마지막 해 계수를 모든 해에 적용 (비교용)."""
    years = sorted(params, key=int)
    T = pr.lab.T
    W = np.zeros((T, len(pr.syms)))
    if hindsight:
        return pr.weights(params[years[-1]])
    for k, y in enumerate(years):
        a = pr.lab.idx(date(int(y), 1, 1))
        b = pr.lab.idx(date(int(years[k + 1]), 1, 1)) if k + 1 < len(years) else T
        if a < b:
            W[a:b] = pr.weights(params[y])[a:b]
    return W


def as_strategy(key: str, name: str, desc: str, syms: list[str], W: np.ndarray) -> E.Strategy:
    def decide(ctx: E.Ctx, n: int) -> dict[str, float]:
        out: dict[str, float] = {}
        for j, s in enumerate(syms):
            v = float(W[ctx.i, j])
            if v > 1e-9:
                out[s] = out.get(s, 0.0) + v
        return out

    return E.Strategy(key, name, desc, "formula", "daily", decide, version=VERSION)


def equation(fam: Family, prm: dict) -> str:
    """사람이 읽을 수 있는 방정식."""
    terms = [(w, FEATURES[k]) for w, k in zip(prm["w"], fam.feats) if abs(w) >= 0.05]
    terms.sort(key=lambda x: -abs(x[0]))
    s = " ".join(f"{'+' if w >= 0 else '−'} {abs(w):.2f}×{n}" for w, n in terms).lstrip("+ ") or "0"
    if s.startswith("− "):
        s = "−" + s[2:]
    if fam.kind == "rank":
        rule = f"상위 {prm['n']}개" + (f", 점수 {prm['thr']:+.2f} 미만은 제외" if prm.get("thr") is not None else "")
        return f"점수 = {s} → {rule}"
    b = prm.get("b", 0.0)
    s += f" {'+' if b >= 0 else '−'} {abs(b):.2f}"
    if fam.kind == "timing":
        return f"점수 = {s} → {prm['h']:.2f} 넘으면 보유, −{prm['h']:.2f} 밑이면 매도"
    return f"점수 = {s} → 비중 = 50% + 점수×50% (0~100%)"


def stability(params: dict[str, dict]) -> float | None:
    """해마다 다시 맞춘 계수의 부호가 얼마나 같은 방향을 유지했는지 (0~1, 계수 크기로 가중).
    낮으면 해마다 정반대 규칙이 나왔다는 뜻 = 신호보다 잡음에 맞췄을 가능성."""
    ws = np.array([params[y]["w"] for y in sorted(params, key=int)], float)
    if len(ws) < 2:
        return None
    mag = np.abs(ws).mean(axis=0)
    if mag.sum() == 0:
        return None
    cons = np.abs(np.sign(ws).mean(axis=0))
    return float((cons * mag).sum() / mag.sum())
