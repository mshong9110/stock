"""AI 비서용 조회 도구 레이어.

- 웹 채팅(Claude API tool use)과 앞으로 만들 MCP 서버가 같은 정의를 씁니다.
  각 도구는 이름, 설명, JSON 스키마, 처리 함수로 이루어져 있고 런타임(ToolContext)만 받습니다.
- 모두 조회 전용입니다. 주문·설정 변경·삭제를 하는 도구는 없습니다.
  (설계안의 propose_order/confirm_order 2단계 주문은 5단계에서 별도로 추가합니다.)
- 결과는 화면용 차트 배열(spark, chart)을 빼고 JSON 문자열로 돌려줍니다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Awaitable, Callable

from msa.assets.models import ASSET_CLASS_LABEL
from msa.market.signals import evaluate

MAX_RESULT_CHARS = 40_000
DROP_KEYS = {"spark", "chart", "links"}  # 화면 그래프용 배열은 비서에게 필요 없음


@dataclass
class ToolContext:
    rt: Any  # msa.web.runtime.Runtime
    wealth: Any  # msa.wealth.service.WealthService


@dataclass
class Tool:
    name: str
    label: str  # 화면에 보여줄 한국어 이름
    description: str
    input_schema: dict
    handler: Callable[[ToolContext, dict], Awaitable[Any]]

    def spec(self) -> dict:
        """Claude API / MCP 공통 형태의 정의."""
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


def _schema(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props or {}, "required": required or [], "additionalProperties": False}


def _strip(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if k not in DROP_KEYS}
    if isinstance(x, list):
        return [_strip(v) for v in x]
    if isinstance(x, float):
        return round(x, 6)
    return x


def _dump(x: Any) -> Any:
    if hasattr(x, "model_dump"):
        return x.model_dump(mode="json")
    return x


# ---- 처리 함수 ---------------------------------------------------------------
async def _portfolio(ctx: ToolContext, a: dict) -> dict:
    v = _dump(await ctx.rt.cache.get(force=bool(a.get("refresh"))))
    cls = a.get("asset_class")
    keep = ("source", "asset_class", "symbol", "name", "currency", "quantity", "avg_price", "last_price",
            "value_krw", "cost_krw", "pl_krw", "pl_rate", "weight", "note")
    pos = [{k: p.get(k) for k in keep} for p in v["positions"] if not cls or p["asset_class"] == cls]
    pos.sort(key=lambda p: -float(p["value_krw"] or 0))
    return {
        "as_of": v["as_of"], "mock": ctx.rt.settings.mock, "usd_krw": v["usd_krw"],
        "total_value_krw": v["total_value_krw"], "total_cost_krw": v["total_cost_krw"],
        "total_pl_krw": v["total_pl_krw"], "total_pl_rate": v["total_pl_rate"],
        "note": "rate·weight 는 비율(0.1 = 10%). 원금(cost)을 입력한 자산만 손익에 합산.",
        "by_class": v["by_class"], "by_source": v["by_source"],
        "sources": v["sources"], "warnings": v["warnings"],
        "positions": pos,
    }


async def _net_worth(ctx: ToolContext, a: dict) -> dict:
    out = await ctx.wealth.summary()
    out["liabilities"] = [_dump(x) for x in ctx.wealth.store.liabilities()]
    return out


async def _allocation(ctx: ToolContext, a: dict) -> dict:
    return await ctx.wealth.allocation()


PERIOD_DAYS = {"3m": 92, "6m": 183, "1y": 366, "all": 3650}


async def _history(ctx: ToolContext, a: dict) -> dict:
    from msa.wealth.analytics import monthly_summary

    days = PERIOD_DAYS.get(a.get("period") or "1y", 366)
    daily = ctx.wealth.daily(days)
    step = max(1, len(daily) // 60)  # 길면 대략 60개 지점으로 줄임 (마지막 날은 항상 포함)
    sampled = daily[::step]
    if daily and sampled[-1] is not daily[-1]:
        sampled.append(daily[-1])
    return {"days_recorded": len(daily), "monthly": monthly_summary(daily), "daily_sampled": sampled}


async def _quotes(ctx: ToolContext, a: dict) -> list:
    syms = [str(s).strip() for s in a.get("symbols") or [] if str(s).strip()][:20]
    if not syms:
        raise ValueError("symbols 가 비어 있습니다")
    return await ctx.rt.quotes(syms)


async def _briefing(ctx: ToolContext, a: dict) -> dict:
    b = await ctx.rt.briefing.get()
    sec = a.get("section") or "all"
    base = {"as_of": b["as_of"], "mock": b["mock"]}
    parts = {
        "summary": {"summary": b["summary"], "dual_momentum": b["dual_momentum"], "notes": b["notes"]},
        "indicators": {"indicators": b["indicators"]},
        "etfs": {"etfs": b["etfs"], "dual_momentum": b["dual_momentum"]},
        "reports": {"reports": b["reports"]},
    }
    if sec == "all":
        for k in ("summary", "indicators", "etfs"):
            base.update(parts[k])
        base["errors"] = b["errors"]
        return base
    base.update(parts[sec])
    return base


async def signals_payload(rt) -> dict:
    """매매 신호 탭과 같은 계산 (주문 없음)."""
    b = await rt.briefing.get()
    rules = rt.signal_rules.load()
    names = {e["symbol"]: e.get("name", e["symbol"]) for e in b["etfs"]}
    missing = [{"symbol": e["symbol"], "name": e.get("name"), "error": e["error"]} for e in b["etfs"] if e.get("error")]
    rows = evaluate(rt.briefing.bars, names, rules, [e["symbol"] for e in b["etfs"]])
    return {"as_of": b["as_of"], "mock": b["mock"], "rules": _dump(rules), "rows": rows + missing,
            "dual_momentum": b["dual_momentum"]}


async def _signals(ctx: ToolContext, a: dict) -> dict:
    p = await signals_payload(ctx.rt)
    sym = (a.get("symbol") or "").strip().upper()
    if sym:
        p["rows"] = [r for r in p["rows"] if str(r.get("symbol", "")).upper() == sym]
    p["note"] = "규칙 기반 신호이며 실제 주문은 나가지 않습니다. perf 는 같은 규칙을 지난 데이터에 적용한 참고치입니다."
    return p


async def _tax(ctx: ToolContext, a: dict) -> dict:
    return await ctx.wealth.tax()


async def _cashflow(ctx: ToolContext, a: dict) -> dict:
    year = int(a.get("year") or date.today().year)
    if not 2000 <= year <= 2100:
        raise ValueError("year 는 2000~2100")
    out = await ctx.wealth.calendar(year)
    out["items"] = [_dump(x) for x in ctx.wealth.store.cashflows()]
    return out


CLASSES = [c.value for c in ASSET_CLASS_LABEL]

TOOLS: list[Tool] = [
    Tool("get_portfolio", "보유 자산 조회",
         "전체 자산 포트폴리오: 토스증권(국내·미국 주식), 업비트(코인), 직접 입력 자산(부동산·예금·금 등)을 원화로 합산한 "
         "총자산, 투자원금, 손익, 자산군·출처별 비중과 종목별 보유 내역. 연동 실패한 출처는 sources[].error 에 있습니다.",
         _schema({
             "asset_class": {"type": "string", "enum": CLASSES,
                             "description": "이 자산군만 보기 (STOCK_KR 국내주식, STOCK_US 미국주식, CRYPTO 코인, "
                                            "REAL_ESTATE 부동산, CASH 현금, OTHER 기타). 생략하면 전체."},
             "refresh": {"type": "boolean", "description": "true 면 캐시(15초)를 무시하고 다시 조회"},
         }), _portfolio),
    Tool("get_net_worth", "순자산·부채 조회",
         "순자산(총자산 - 부채), 부채 비율, 월 상환액, 연 이자, 부채 종류별 잔액과 부채 목록(금리, 만기 등).",
         _schema(), _net_worth),
    Tool("get_allocation", "목표 비중·리밸런싱 조회",
         "사용자가 정한 목표 자산 배분(주식·코인·부동산·현금·기타)과 현재 비중의 차이, 허용 범위(band) 이탈 여부, "
         "리밸런싱에 필요한 매수·매도 금액.",
         _schema(), _allocation),
    Tool("get_asset_history", "자산 추이 조회",
         "하루 한 번 저장된 총자산·원금·부채·순자산 기록. 월별 투자수익(총자산 증감 - 원금 증감)과 수익률, "
         "그리고 기간 내 일별 값을 약 60개 지점으로 줄인 목록.",
         _schema({"period": {"type": "string", "enum": list(PERIOD_DAYS), "description": "기간 (기본 1y)"}}), _history),
    Tool("get_quotes", "시세 조회",
         "현재가 조회. 국내 6자리 종목코드(예: 005930)와 미국 티커(예: AAPL)는 토스증권, 코인 심볼(예: BTC)은 업비트 원화 마켓.",
         _schema({"symbols": {"type": "array", "items": {"type": "string"}, "maxItems": 20,
                              "description": "종목코드·티커·코인 심볼 목록 (최대 20개)"}}, ["symbols"]), _quotes),
    Tool("get_market_briefing", "시장 브리핑 조회",
         "시장 브리핑 탭의 데이터: 규칙으로 만든 오늘의 요약 문장, 금리·물가·환율 등 주요 지표(FRED, 한국은행 ECOS), "
         "관심 ETF·코인의 1·3·12개월 수익률과 200일선 대비 위치, 듀얼 모멘텀 신호, 기관 보고서 제목.",
         _schema({"section": {"type": "string", "enum": ["all", "summary", "indicators", "etfs", "reports"],
                              "description": "일부만 볼 때 지정 (기본 all, reports 는 따로 요청)"}}), _briefing),
    Tool("get_signals", "매매 신호 조회",
         "매매 신호 탭의 규칙 기반 신호(주문 없음): 종목별 매수·매도·대기 판단과 근거, 지표 값(RSI, MACD, ADX 등), "
         "같은 규칙의 최근 성과(수익률, 최대낙폭, 승률)와 현재 규칙 설정.",
         _schema({"symbol": {"type": "string", "description": "이 종목만 보기 (생략하면 관심 종목 전체)"}}), _signals),
    Tool("get_tax_summary", "세금 추정 조회",
         "올해 해외주식 양도소득세(250만원 공제) 추정과 금융소득(배당·이자) 종합과세 기준(2천만원) 대비 현황.",
         _schema(), _tax),
    Tool("get_cashflow_calendar", "현금흐름 조회",
         "월별 배당·이자·월세 등 들어오는 돈과 대출 상환 등 나가는 돈 달력, 연간 합계와 등록된 현금흐름 항목.",
         _schema({"year": {"type": "integer", "description": "연도 (기본 올해)"}}), _cashflow),
]
BY_NAME = {t.name: t for t in TOOLS}


def validate_args(tool: Tool, args: Any) -> str | None:
    """스키마의 기본 조건만 확인 (스트리밍 입력이 잘렸거나 타입이 틀린 경우를 걸러냄)."""
    if not isinstance(args, dict):
        return "입력이 객체가 아닙니다"
    props = tool.input_schema["properties"]
    for k in tool.input_schema.get("required", []):
        if k not in args:
            return f"{k} 가 필요합니다"
    types = {"string": str, "boolean": bool, "integer": int, "array": list}
    for k, v in args.items():
        if k not in props:
            return f"알 수 없는 입력: {k}"
        p = props[k]
        t = types.get(p.get("type"))
        if t and (not isinstance(v, t) or (t is int and isinstance(v, bool))):
            return f"{k} 의 형식이 맞지 않습니다"
        if "enum" in p and v not in p["enum"]:
            return f"{k} 는 {p['enum']} 중 하나여야 합니다"
    return None


async def run_tool(ctx: ToolContext, name: str, args: Any) -> tuple[str, bool]:
    """(결과 JSON 문자열, 오류 여부)."""
    tool = BY_NAME.get(name)
    if tool is None:
        return json.dumps({"error": f"없는 도구: {name}"}, ensure_ascii=False), True
    bad = validate_args(tool, args)
    if bad:
        return json.dumps({"error": bad}, ensure_ascii=False), True
    try:
        data = _strip(_dump(await tool.handler(ctx, args)))
    except Exception as e:  # noqa: BLE001 - 도구 실패는 Claude 에게 알리고 대화는 계속
        return json.dumps({"error": str(e)[:400]}, ensure_ascii=False), True
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + ' …(결과가 길어 잘렸습니다. 범위를 좁혀 다시 요청하세요)'
    return text, False
