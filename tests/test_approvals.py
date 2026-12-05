from datetime import UTC, datetime, timedelta
from decimal import Decimal

from msa.broker.models import OrderRequest, OrderType, Side
from msa.config import Settings
from msa.gateway import TradingDisabledError
from msa.notify.approvals import ApprovalService, ApprovalStore, Status
from msa.notify.hub import NotifyHub, normalize_phone, parse_reply

ORDER = OrderRequest(symbol="005930", side=Side.BUY, order_type=OrderType.LIMIT, quantity=Decimal(1), price=Decimal(70000))
MY = "010-1234-5678"


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 5, tzinfo=UTC)

    def __call__(self):
        return self.t


class FakeSms:
    def __init__(self):
        self.sent = []

    async def send(self, to, text):
        self.sent.append((to, text))

    async def aclose(self):
        pass


def make(tmp_path, executor=None):
    clock = Clock()
    calls = []

    async def blocked(order):
        calls.append(order)
        raise TradingDisabledError("실주문 꺼짐")

    svc = ApprovalService(ApprovalStore(tmp_path / "a.db", now=clock), executor or blocked, ttl_min=10)
    sms = FakeSms()
    hub = NotifyHub(Settings(MSA_DATA_DIR=tmp_path, MSA_NOTIFY_PHONE=MY), svc, sms, inbox=object())
    return svc, hub, sms, clock, calls


def test_parse_and_normalize():
    assert parse_reply("승인 12 482913") == (True, 12, "482913")
    assert parse_reply(" 거절 #3 ") == (False, 3, None)
    assert parse_reply("승인 12 4829") is None and parse_reply("안녕") is None
    assert normalize_phone("+82 10-1234-5678") == "01012345678"


async def test_code_required_and_gateway_still_enforced(tmp_path):
    svc, hub, sms, _, calls = make(tmp_path)
    c = svc.propose(ORDER, "테스트 규칙", "rule")
    assert "005930" in c.proposal.label
    await hub.announce(c)
    assert c.code in sms.sent[0][1] and sms.sent[0][0] == MY
    assert await hub.handle_sms("01099990000", f"승인 {c.proposal.id} {c.code}") is None  # 모르는 번호 무시
    d = await hub.handle_sms("+821012345678", f"승인 {c.proposal.id} {c.code}")
    # 승인돼도 게이트웨이가 막으면 주문 안 됨
    assert d.proposal.status == Status.BLOCKED and len(calls) == 1
    d2 = await hub.handle_sms(MY, f"승인 {c.proposal.id} {c.code}")  # 재사용 불가
    assert not d2.ok and len(calls) == 1


async def test_wrong_code_locks_and_expiry(tmp_path):
    svc, hub, _, clock, calls = make(tmp_path)
    p = svc.propose(ORDER, "r", "rule").proposal
    for _ in range(3):
        d = await hub.handle_sms(MY, f"승인 {p.id} 000000")
    assert d.proposal.status == Status.LOCKED and not calls
    c = svc.propose(ORDER, "r", "rule")
    clock.t += timedelta(minutes=11)
    d = await hub.handle_sms(MY, f"승인 {c.proposal.id} {c.code}")
    assert d.proposal.status == Status.EXPIRED and not calls


async def test_reject_without_code_and_simulated(tmp_path):
    async def sim(order):
        return {"simulated": True}

    svc, hub, _, _, _ = make(tmp_path, sim)
    p = svc.propose(ORDER, "r", "rule").proposal
    d = await hub.handle_sms(MY, f"거절 {p.id}")
    assert d.proposal.status == Status.REJECTED
    c = svc.propose(ORDER, "r", "rule", is_test=True)
    d = await svc.decide(c.proposal.id, True, None, "local", via="web")
    assert d.proposal.status == Status.SIMULATED


async def test_inbox_baseline_and_dedupe(tmp_path):
    from msa.notify.smsgate import InboundSms

    svc, hub, _, _, calls = make(tmp_path)
    c = svc.propose(ORDER, "r", "rule")
    msgs = [InboundSms(id="old", sender=MY, text=f"승인 {c.proposal.id} {c.code}")]

    class Inbox:
        async def inbox(self):
            return list(msgs)

    hub.inbox = Inbox()
    assert await hub.poll_once() == 0 and not calls  # 켜기 전 문자는 처리 안 함
    msgs.append(InboundSms(id="new", sender=MY, text=f"거절 {c.proposal.id}"))
    assert await hub.poll_once() == 1 and await hub.poll_once() == 0
    assert svc.store.get(c.proposal.id).status == Status.REJECTED
