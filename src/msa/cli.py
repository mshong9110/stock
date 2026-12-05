"""명령줄 도구.

    msa check                 연결 점검 (토큰 발급, 계좌, 시세)
    msa quote 005930 AAPL     현재가
    msa holdings              보유 종목
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from msa.broker.toss.errors import TossApiError
from msa.config import load_settings
from msa.gateway import build_gateway


def _fmt(v, nd=2) -> str:
    if v is None:
        return "-"
    return f"{v:,.{nd}f}"


async def cmd_check(gw) -> int:
    broker = gw.broker
    print("1) 토큰 발급 ...", end=" ")
    await broker.client.tokens.get()
    print("OK")
    print("2) 계좌 조회 ...", end=" ")
    accounts = await broker.list_accounts()
    print(f"OK ({len(accounts)}개: " + ", ".join(f"{a.seq}/{a.type}" for a in accounts) + ")")
    seq = await broker.ensure_account()
    print(f"   사용 계좌: {seq}")
    print("3) 시세 조회 (005930, AAPL) ...", end=" ")
    qs = await gw.get_quotes(["005930", "AAPL"])
    print("OK " + ", ".join(f"{q.symbol}={_fmt(q.last_price)} {q.currency or ''}" for q in qs))
    print(f"4) 실주문 스위치: {'켜짐' if gw.settings.trading_enabled else '꺼짐 (안전)'}")
    return 0


async def cmd_quote(gw, symbols: list[str]) -> int:
    for q in await gw.get_quotes(symbols):
        print(f"{q.symbol:<10} {_fmt(q.last_price):>14} {q.currency or ''}  {q.timestamp or ''}")
    return 0


async def cmd_holdings(gw) -> int:
    p = await gw.get_portfolio()
    print(f"{'종목':<10} {'이름':<16} {'수량':>10} {'평균가':>12} {'현재가':>12} {'평가금액':>14} {'수익률':>8}")
    for h in p.holdings:
        rate = f"{h.profit_rate * 100:.2f}%" if h.profit_rate is not None else "-"
        print(
            f"{h.symbol:<10} {h.name[:16]:<16} {_fmt(h.quantity, 4):>10} {_fmt(h.avg_price):>12} "
            f"{_fmt(h.last_price):>12} {_fmt(h.market_value, 0):>14} {rate:>8}"
        )
    usd = f", USD {_fmt(p.purchase_usd)}" if p.purchase_usd is not None else ""
    print(f"\n투자원금: KRW {_fmt(p.purchase_krw, 0)}{usd}")
    return 0


async def _run(args) -> int:
    settings = load_settings()
    gw = build_gateway(settings)
    try:
        if args.cmd == "check":
            return await cmd_check(gw)
        if args.cmd == "quote":
            return await cmd_quote(gw, args.symbols)
        if args.cmd == "holdings":
            return await cmd_holdings(gw)
        return 2
    except TossApiError as e:
        print(f"\n오류: {e}", file=sys.stderr)
        if e.status == 403:
            print("힌트: 토스증권 WTS > 설정 > Open API > 허용 IP 에 이 PC의 공인 IP를 등록했는지 확인하세요.", file=sys.stderr)
        return 1
    finally:
        await gw.aclose()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="msa", description="MS 주식 비서")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="연결 점검")
    q = sub.add_parser("quote", help="현재가 조회")
    q.add_argument("symbols", nargs="+")
    sub.add_parser("holdings", help="보유 종목 조회")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    try:
        return asyncio.run(_run(args))
    except RuntimeError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
