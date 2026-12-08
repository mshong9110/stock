"""AI 추천 전략: 매달 말 Claude 에게 그날까지의 지표만 보여 주고 담을 ETF 와 비중을 받습니다.

- 과거 백테스트에는 쓰지 않습니다. Claude 는 과거에 무슨 일이 있었는지 이미 알고 있어서 공정한 시험이 안 되기 때문입니다.
  그래서 '모의투자'에서만, 판단한 날 이후의 실제 시세로 평가합니다.
- 판단은 sim_ai 표에 날짜별로 저장하고, 엔진은 저장된 판단을 그대로 따릅니다 (같은 데이터면 같은 결과).
- 주문 기능은 없습니다. 결과는 가상 계좌에만 반영됩니다.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any, Callable

from msa.sim.engine import Ctx, Panel, Strategy
from msa.sim.universe import ASSETS, BY_SYMBOL

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_PICKS = 5
AI_KEY = "ai_claude"
AI_VERSION = "1"

SYSTEM = """당신은 개인 투자 실험 프로그램 안에서 가상 계좌(원금 1,000만 원)를 운용하는 포트폴리오 매니저입니다.
매달 말 한 번, 주어진 ETF 후보 중에서 다음 한 달 동안 담을 종목과 비중을 정합니다.

목표: 같은 기간 S&P 500(SPY)과 KODEX 200을 그냥 들고 있는 것보다 위험 대비 높은 수익을 내는 것.
평가는 원화 기준이며, 미국 ETF 는 원/달러 환율 변동도 수익에 포함됩니다. 매매마다 국내 0.065%, 미국 0.25% 비용이 듭니다.

규칙
- 후보 목록에 있는 종목만 고릅니다. 최대 5개.
- 비중 합계는 1 이하. 1보다 적으면 나머지는 현금(이자 없음)으로 둡니다.
- 제공된 숫자만 근거로 판단하고, 학습 데이터에서 아는 이후 사건을 추측해 쓰지 않습니다. 데이터 기준일 이후는 모르는 것으로 합니다.
- 레버리지 ETF 는 후보에 없습니다.
- 이유는 한국어로 짧고 구체적으로, 숫자를 인용해 씁니다."""


def snapshot(p: Panel, i: int) -> dict:
    """결정일 i 종가 기준 후보 지표. 여기 없는 정보는 AI 에게 주지 않습니다."""
    ctx = Ctx(p, i)
    rows = []
    for a in ASSETS:
        if a.kind == "lever" or not ctx.has(a.symbol, 260):
            continue
        r = {d: ctx.ret(a.symbol, n) for d, n in (("1m", 21), ("3m", 63), ("6m", 126), ("12m", 252))}
        ma = ctx.sma(a.symbol, 200)
        hi = max(x for x in p.close[a.symbol][i - 251: i + 1] if x is not None)
        rows.append({
            "symbol": a.symbol, "name": a.name, "market": a.market, "kind": a.kind,
            **{f"ret_{k}": round(v * 100, 1) if v is not None else None for k, v in r.items()},
            "vs_200d_pct": round((ctx.px(a.symbol) / ma - 1) * 100, 1) if ma else None,
            "vol_60d_pct": round((ctx.vol(a.symbol, 60) or 0) * 100, 1),
            "from_52w_high_pct": round((ctx.px(a.symbol) / hi - 1) * 100, 1),
        })
    return {"as_of": p.dates[i].isoformat(), "candidates": rows,
            "note": "수익률·이동평균·변동성은 모두 원화 환산 기준(%)."}


def schema(symbols: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "이번 달 판단 요약 (3문장 이내)"},
            "picks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string", "enum": symbols},
                        "weight": {"type": "number", "description": "0~1"},
                        "reason": {"type": "string"},
                    },
                    "required": ["symbol", "weight", "reason"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["summary", "picks"],
        "additionalProperties": False,
    }


def clean(data: dict, allowed: set[str]) -> dict:
    """모델 답을 그대로 믿지 않고 규칙에 맞게 정리합니다."""
    picks = [x for x in data.get("picks", []) if x.get("symbol") in allowed and float(x.get("weight", 0)) > 0]
    merged: dict[str, dict] = {}
    for x in picks:
        m = merged.setdefault(x["symbol"], {"symbol": x["symbol"], "weight": 0.0, "reason": x.get("reason", "")})
        m["weight"] += float(x["weight"])
    picks = sorted(merged.values(), key=lambda x: -x["weight"])[:MAX_PICKS]
    tot = sum(x["weight"] for x in picks)
    if tot > 1:
        for x in picks:
            x["weight"] /= tot
    for x in picks:
        x["weight"] = round(x["weight"], 4)
        x["name"] = BY_SYMBOL[x["symbol"]].name
    return {"summary": str(data.get("summary", ""))[:1200], "picks": picks}


async def decide(client, model: str, snap: dict) -> dict:
    allowed = sorted(r["symbol"] for r in snap["candidates"])
    resp = await client.beta.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": "데이터 기준일 종가까지의 후보 지표입니다. 다음 한 달 동안 담을 종목과 비중을 정해 주세요.\n\n"
                   + json.dumps(snap, ensure_ascii=False)}],
        thinking={"type": "adaptive"},
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": schema(allowed)}},
        betas=[FALLBACK_BETA],
        fallbacks="default",
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude 가 이번 요청에 답하지 않았습니다 (refusal).")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("답이 너무 길어 잘렸습니다. 다시 시도해 주세요.")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    out = clean(json.loads(text), set(allowed))
    out["model"] = resp.model
    out["usage"] = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
    return out


def strategy(decisions: list[dict]) -> Strategy:
    """저장된 판단을 따르는 전략. 판단일 종가 기준 결정 → 다음 거래일 시가 체결."""
    ds = sorted(decisions, key=lambda x: x["date"])

    def f(ctx: Ctx, n: int) -> dict[str, float]:
        today = ctx.today.isoformat()
        cur = None
        for x in ds:
            if x["date"] <= today:
                cur = x
        if not cur:
            return {}
        return {x["symbol"]: x["weight"] for x in cur["picks"] if ctx.has(x["symbol"])}

    return Strategy(AI_KEY, "AI 추천 (Claude)", "매달 말 Claude 가 그날까지의 지표만 보고 ETF 최대 5개와 비중을 정합니다. "
                    "모의투자 전용 (과거 백테스트는 Claude 가 결과를 알고 있어 하지 않음)", "ai", "daily", f, version=AI_VERSION)


def last_month_end(p: Panel) -> date | None:
    for i in range(len(p.dates) - 2, -1, -1):
        if p.dates[i + 1].month != p.dates[i].month:
            return p.dates[i]
    return None


def is_due(p: Panel, decisions: list[dict]) -> bool:
    if not decisions:
        return True
    last = max(x["date"] for x in decisions)
    me = last_month_end(p)
    return me is not None and last < me.isoformat()


ClientFactory = Callable[[str], Any]
