"""대표 차트 지표 계산 (순수 함수, 외부 라이브러리 없음).

모든 함수는 입력과 같은 길이의 리스트를 돌려주며, 값을 계산할 수 없는 앞부분은 None 입니다.
정의는 각 지표 창시자의 원래 공식(와일더 평활 등)을 따릅니다.
"""

from __future__ import annotations

from typing import Sequence

Num = float | None


def sma(x: Sequence[float], n: int) -> list[Num]:
    out: list[Num] = [None] * len(x)
    s = 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(x: Sequence[float], n: int) -> list[Num]:
    out: list[Num] = [None] * len(x)
    if len(x) < n:
        return out
    k = 2 / (n + 1)
    e = sum(x[:n]) / n
    out[n - 1] = e
    for i in range(n, len(x)):
        e = x[i] * k + e * (1 - k)
        out[i] = e
    return out


def _wilder(x: Sequence[float], n: int, start: int = 0) -> list[Num]:
    """와일더 평활(RMA). x[start:] 의 첫 n 개 평균에서 시작."""
    out: list[Num] = [None] * len(x)
    if len(x) - start < n:
        return out
    a = sum(x[start:start + n]) / n
    out[start + n - 1] = a
    for i in range(start + n, len(x)):
        a = (a * (n - 1) + x[i]) / n
        out[i] = a
    return out


def rsi(c: Sequence[float], n: int = 14) -> list[Num]:
    out: list[Num] = [None] * len(c)
    if len(c) <= n:
        return out
    gains = [0.0] + [max(c[i] - c[i - 1], 0.0) for i in range(1, len(c))]
    losses = [0.0] + [max(c[i - 1] - c[i], 0.0) for i in range(1, len(c))]
    ag, al = _wilder(gains, n, 1), _wilder(losses, n, 1)
    for i in range(len(c)):
        if ag[i] is None:
            continue
        out[i] = 100.0 if al[i] == 0 else 100 - 100 / (1 + ag[i] / al[i])
    return out


def williams_r(h: Sequence[float], l: Sequence[float], c: Sequence[float], n: int = 14) -> list[Num]:
    out: list[Num] = [None] * len(c)
    for i in range(n - 1, len(c)):
        hh, ll = max(h[i - n + 1:i + 1]), min(l[i - n + 1:i + 1])
        out[i] = -50.0 if hh == ll else (hh - c[i]) / (hh - ll) * -100
    return out


def stochastic(h, l, c, n: int = 14, smooth: int = 3) -> tuple[list[Num], list[Num]]:
    k_raw = [None if v is None else v + 100 for v in williams_r(h, l, c, n)]
    vals = [v for v in k_raw if v is not None]
    k_s = sma(vals, smooth)
    d_s = sma([v for v in k_s if v is not None], smooth)
    pad = len(c) - len(vals)
    k = [None] * pad + k_s
    pad_d = len(c) - len(d_s)
    d = [None] * pad_d + d_s
    return k, d


def macd(c: Sequence[float], fast: int = 12, slow: int = 26, sig: int = 9) -> tuple[list[Num], list[Num], list[Num]]:
    ef, es = ema(c, fast), ema(c, slow)
    line = [None if a is None or b is None else a - b for a, b in zip(ef, es)]
    vals = [v for v in line if v is not None]
    s = ema(vals, sig)
    signal = [None] * (len(c) - len(vals)) + s
    hist = [None if a is None or b is None else a - b for a, b in zip(line, signal)]
    return line, signal, hist


def bollinger(c: Sequence[float], n: int = 20, k: float = 2.0) -> tuple[list[Num], list[Num], list[Num]]:
    mid = sma(c, n)
    up: list[Num] = [None] * len(c)
    lo: list[Num] = [None] * len(c)
    for i in range(n - 1, len(c)):
        w = c[i - n + 1:i + 1]
        m = mid[i]
        sd = (sum((v - m) ** 2 for v in w) / n) ** 0.5
        up[i], lo[i] = m + k * sd, m - k * sd
    return lo, mid, up


def atr(h, l, c, n: int = 14) -> list[Num]:
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
    return _wilder(tr, n)


def adx(h, l, c, n: int = 14) -> list[Num]:
    m = len(c)
    out: list[Num] = [None] * m
    if m < 2 * n + 1:
        return out
    pdm = [0.0] + [max(h[i] - h[i - 1], 0) if h[i] - h[i - 1] > l[i - 1] - l[i] else 0.0 for i in range(1, m)]
    ndm = [0.0] + [max(l[i - 1] - l[i], 0) if l[i - 1] - l[i] > h[i] - h[i - 1] else 0.0 for i in range(1, m)]
    tr = [0.0] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, m)]
    str_, sp, sn = _wilder(tr, n, 1), _wilder(pdm, n, 1), _wilder(ndm, n, 1)
    dx = [0.0] * m
    first = None
    for i in range(m):
        if str_[i] is None or str_[i] == 0:
            continue
        pdi, ndi = 100 * sp[i] / str_[i], 100 * sn[i] / str_[i]
        dx[i] = 0.0 if pdi + ndi == 0 else 100 * abs(pdi - ndi) / (pdi + ndi)
        first = i if first is None else first
    if first is None:
        return out
    a = _wilder(dx, n, first)
    return a
