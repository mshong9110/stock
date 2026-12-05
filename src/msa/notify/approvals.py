"""주문 승인: 제안 → (문자·텔레그램·화면으로 알림) → 사용자가 승인/거절 → 게이트웨이로 실행 또는 취소.

안전 규칙
- 문자 승인은 제안마다 새로 만든 일회용 6자리 코드가 맞아야 하고, 코드는 해시만 저장합니다.
- 정해진 시간(기본 10분)이 지나면 만료되어 승인할 수 없습니다.
- 코드가 3번 틀리면 그 제안은 잠기고 취소됩니다.
- 상태 변경은 'PENDING 일 때만' 원자적으로 바뀌어 같은 제안이 두 번 실행되지 않습니다.
- 승인돼도 주문은 반드시 BrokerGateway.place_order 를 거칩니다. 실주문 스위치·리스크 한도를 우회하는 경로는 없습니다.
- 발신자 확인(내 휴대폰 번호에서 온 답장인지)은 문자 수신 쪽에서 하고, 여기서는 via 로 기록만 합니다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from msa.broker.models import OrderRequest

MAX_ATTEMPTS = 3


class Status(StrEnum):
    PENDING = "PENDING"
    EXECUTING = "EXECUTING"
    EXECUTED = "EXECUTED"  # 브로커가 주문을 접수함
    SIMULATED = "SIMULATED"  # 모의 모드 또는 테스트 제안: 주문을 보내지 않음
    BLOCKED = "BLOCKED"  # 승인됐지만 게이트웨이(실주문 스위치·리스크 한도)가 거부
    FAILED = "FAILED"  # 브로커 오류
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    LOCKED = "LOCKED"  # 코드 오입력 초과로 취소


STATUS_LABEL = {
    Status.PENDING: "승인 대기", Status.EXECUTING: "실행 중", Status.EXECUTED: "주문 접수",
    Status.SIMULATED: "모의 실행", Status.BLOCKED: "승인됨 · 주문 차단", Status.FAILED: "주문 실패",
    Status.REJECTED: "거절", Status.EXPIRED: "만료", Status.LOCKED: "잠김(코드 오입력)",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL,
    order_json TEXT NOT NULL,
    label TEXT NOT NULL,
    reason TEXT NOT NULL,
    source TEXT NOT NULL,
    is_test INTEGER NOT NULL DEFAULT 0,
    salt TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    decided_at TEXT,
    decided_via TEXT,
    result TEXT
);
CREATE TABLE IF NOT EXISTS inbound_seen (
    msg_id TEXT PRIMARY KEY,
    seen_at TEXT NOT NULL
);
"""


class Proposal(BaseModel):
    id: int
    created_at: datetime
    expires_at: datetime
    status: Status
    status_label: str
    order: OrderRequest
    label: str
    reason: str
    source: str
    is_test: bool
    attempts: int
    decided_at: datetime | None = None
    decided_via: str | None = None
    result: str | None = None


class Created(BaseModel):
    """방금 만든 제안과 알림에 넣을 일회용 비밀 (저장소에는 해시만 남음)."""

    proposal: Proposal
    code: str


class Decision(BaseModel):
    ok: bool
    message: str
    proposal: Proposal | None = None


def _h(salt: str, secret: str) -> str:
    return hashlib.sha256(f"{salt}:{secret}".encode()).hexdigest()


def describe(o: OrderRequest, name: str | None = None) -> str:
    side = "매수" if o.side == "BUY" else "매도"
    who = f"{name}({o.symbol})" if name and name != o.symbol else o.symbol
    if o.amount is not None:
        qty = f"{o.amount:,} 금액"
    else:
        qty = f"{o.quantity:,}주" if o.quantity is not None else "?주"
    px = "시장가" if o.order_type == "MARKET" else (f"지정가 {o.price:,}" if o.price is not None else "지정가")
    return f"{who} {qty} {px} {side}"


Executor = Callable[[OrderRequest], Awaitable[dict]]


class ApprovalStore:
    def __init__(self, path: Path, now: Callable[[], datetime] | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.now = now or (lambda: datetime.now(UTC))
        with self._c() as c:
            c.executescript(SCHEMA)

    def _c(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    def _row(self, r: sqlite3.Row) -> Proposal:
        d = dict(r)
        d["order"] = OrderRequest.model_validate_json(d.pop("order_json"))
        d["is_test"] = bool(d["is_test"])
        d["status_label"] = STATUS_LABEL[Status(d["status"])]
        return Proposal.model_validate(d)

    def create(self, order: OrderRequest, label: str, reason: str, source: str, ttl_min: int, is_test: bool) -> Created:
        code = f"{secrets.randbelow(10**6):06d}"
        salt = secrets.token_hex(8)
        now = self.now()
        with self._c() as c:
            cur = c.execute(
                "INSERT INTO approvals (created_at, expires_at, status, order_json, label, reason, source, is_test, salt,"
                " code_hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (now.isoformat(), (now + timedelta(minutes=ttl_min)).isoformat(), Status.PENDING,
                 order.model_dump_json(), label, reason, source, int(is_test), salt, _h(salt, code)),
            )
            pid = cur.lastrowid
        return Created(proposal=self.get(pid), code=code)

    def get(self, pid: int) -> Proposal | None:
        with self._c() as c:
            r = c.execute("SELECT * FROM approvals WHERE id=?", (pid,)).fetchone()
        return self._row(r) if r else None

    def secrets_of(self, pid: int) -> tuple[str, str] | None:
        with self._c() as c:
            r = c.execute("SELECT salt, code_hash FROM approvals WHERE id=?", (pid,)).fetchone()
        return tuple(r) if r else None

    def list(self, limit: int = 50) -> list[Proposal]:
        with self._c() as c:
            rows = c.execute("SELECT * FROM approvals ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [self._row(r) for r in rows]

    def bump_attempts(self, pid: int) -> int:
        with self._c() as c:
            c.execute("UPDATE approvals SET attempts = attempts + 1 WHERE id=?", (pid,))
            return c.execute("SELECT attempts FROM approvals WHERE id=?", (pid,)).fetchone()[0]

    def transition(self, pid: int, frm: Status, to: Status, via: str | None = None, result: str | None = None) -> bool:
        """frm 상태일 때만 to 로 바꿉니다. 바뀌었으면 True (동시 승인·중복 실행 방지)."""
        with self._c() as c:
            cur = c.execute(
                "UPDATE approvals SET status=?, decided_at=COALESCE(decided_at, ?), decided_via=COALESCE(?, decided_via),"
                " result=COALESCE(?, result) WHERE id=? AND status=?",
                (to, self.now().isoformat(), via, result, pid, frm),
            )
            return cur.rowcount == 1

    def mark_seen(self, msg_id: str) -> bool:
        """받은 문자를 한 번만 처리하기 위한 기록. 처음 보는 문자면 True."""
        with self._c() as c:
            cur = c.execute("INSERT OR IGNORE INTO inbound_seen VALUES (?, ?)", (msg_id, self.now().isoformat()))
            return cur.rowcount == 1

    def expire_due(self) -> list[Proposal]:
        now = self.now().isoformat()
        with self._c() as c:
            ids = [r[0] for r in c.execute(
                "SELECT id FROM approvals WHERE status=? AND expires_at <= ?", (Status.PENDING, now)).fetchall()]
        return [p for i in ids if self.transition(i, Status.PENDING, Status.EXPIRED, result="시간 초과") and (p := self.get(i))]


class ApprovalService:
    def __init__(self, store: ApprovalStore, executor: Executor, ttl_min: int = 10):
        self.store = store
        self.executor = executor
        self.ttl_min = ttl_min

    def propose(self, order: OrderRequest, reason: str, source: str, name: str | None = None,
                is_test: bool = False) -> Created:
        return self.store.create(order, describe(order, name), reason, source, self.ttl_min, is_test)

    def _check(self, pid: int, secret: str | None, kind: str) -> Decision | Proposal:
        p = self.store.get(pid)
        if p is None:
            return Decision(ok=False, message=f"#{pid} 제안을 찾을 수 없습니다.")
        if p.status != Status.PENDING:
            return Decision(ok=False, message=f"#{pid} 은(는) 이미 처리되었습니다 ({p.status_label}).", proposal=p)
        if self.store.now() >= p.expires_at:
            self.store.transition(pid, Status.PENDING, Status.EXPIRED, result="시간 초과")
            return Decision(ok=False, message=f"#{pid} 은(는) 만료되었습니다.", proposal=self.store.get(pid))
        if kind == "local":
            return p  # 이 PC 의 웹 화면 (localhost + 위조 요청 차단 헤더)
        salt, code_hash = self.store.secrets_of(pid)
        if not secret or not hmac.compare_digest(_h(salt, secret.strip()), code_hash):
            n = self.store.bump_attempts(pid)
            if n >= MAX_ATTEMPTS:
                self.store.transition(pid, Status.PENDING, Status.LOCKED, result="코드 오입력 초과로 취소")
                return Decision(ok=False, message=f"코드가 {n}번 틀려 #{pid} 제안을 취소했습니다.",
                                proposal=self.store.get(pid))
            return Decision(ok=False, message=f"코드가 맞지 않습니다 ({n}/{MAX_ATTEMPTS}).", proposal=self.store.get(pid))
        return p

    async def decide(self, pid: int, approve: bool, secret: str | None, kind: str, via: str) -> Decision:
        """kind: 'code'(문자 답장의 6자리 코드 확인), 'local'(이 PC 의 웹 화면)."""
        assert kind in ("code", "local")
        chk = self._check(pid, secret, kind)
        if isinstance(chk, Decision):
            return chk
        p = chk
        if not approve:
            if not self.store.transition(pid, Status.PENDING, Status.REJECTED, via=via, result="사용자 거절"):
                return Decision(ok=False, message="이미 처리되었습니다.", proposal=self.store.get(pid))
            return Decision(ok=True, message=f"#{pid} 거절했습니다. 주문하지 않습니다.", proposal=self.store.get(pid))

        if not self.store.transition(pid, Status.PENDING, Status.EXECUTING, via=via):
            return Decision(ok=False, message="이미 처리되었습니다.", proposal=self.store.get(pid))
        if p.is_test:
            self.store.transition(pid, Status.EXECUTING, Status.SIMULATED, result="테스트 제안이라 주문을 보내지 않았습니다.")
            return Decision(ok=True, message=f"#{pid} 승인 확인 (테스트라 주문은 보내지 않았습니다).",
                            proposal=self.store.get(pid))
        from msa.gateway import TradingDisabledError

        try:
            res = await self.executor(p.order)
        except TradingDisabledError as e:
            self.store.transition(pid, Status.EXECUTING, Status.BLOCKED, result=str(e))
            return Decision(ok=False, message=f"#{pid} 승인됐지만 주문은 차단됐습니다: {e}", proposal=self.store.get(pid))
        except Exception as e:  # noqa: BLE001 - 브로커 오류. 재시도하지 않음(중복 주문 방지)
            self.store.transition(pid, Status.EXECUTING, Status.FAILED, result=f"{type(e).__name__}: {e}"[:300])
            return Decision(ok=False, message=f"#{pid} 주문 실패: {str(e)[:150]}", proposal=self.store.get(pid))
        status = Status.SIMULATED if res.get("simulated") else Status.EXECUTED
        self.store.transition(pid, Status.EXECUTING, status, result=json.dumps(res, ensure_ascii=False, default=str)[:500])
        msg = "모의 실행했습니다 (실제 주문 아님)." if status == Status.SIMULATED else "주문을 보냈습니다."
        return Decision(ok=True, message=f"#{pid} 승인, {msg}", proposal=self.store.get(pid))
