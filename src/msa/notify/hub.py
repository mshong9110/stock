"""알림 허브: 내 휴대폰으로 문자를 보내고, 내 휴대폰에서 온 답장을 읽어 승인 서비스로 넘깁니다.

번호 두 개
- 내 휴대폰(notify_phone): 평소 쓰는 번호. 알림을 받고 여기서 답장합니다.
- 프로그램 쪽 번호: 문자를 보내고 답장을 받는 번호 (안드로이드 중계 폰의 유심, 또는 솔라피 발신번호).
  솔라피는 답장을 받을 수 없어 알림 전용입니다.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import timedelta

from msa.config import Settings
from msa.notify.approvals import ApprovalService, Created, Decision
from msa.notify.sms import SolapiSms
from msa.notify.smsgate import SmsGate

log = logging.getLogger(__name__)

# 답장 형식: "승인 12 482913" / "거절 12 482913" (거절은 코드 생략 가능)
REPLY_RE = re.compile(r"^\s*(승인|거절|ㅇㅋ|ok|yes|y|no|n)\s*#?\s*(\d+)\s*(\d{6})?\s*$", re.I)
APPROVE_WORDS = {"승인", "ㅇㅋ", "ok", "yes", "y"}


def parse_reply(text: str) -> tuple[bool, int, str | None] | None:
    m = REPLY_RE.match(text or "")
    if not m:
        return None
    return m.group(1).lower() in APPROVE_WORDS, int(m.group(2)), m.group(3)


def normalize_phone(p: str) -> str:
    d = re.sub(r"\D", "", p or "")
    if d.startswith("82") and len(d) >= 11:
        d = "0" + d[2:]
    return d


class NotifyHub:
    def __init__(self, settings: Settings, approvals: ApprovalService, sender=None, inbox: SmsGate | None = None):
        self.s = settings
        self.approvals = approvals
        self.sender = sender  # .send(to, text) 를 가진 객체 (SmsGate 또는 SolapiSms)
        self.inbox = inbox  # 답장 수신 (중계 폰일 때만)
        self.last_poll_error: str | None = None
        self._baselined = False

    @classmethod
    def from_settings(cls, s: Settings, approvals: ApprovalService) -> NotifyHub:
        if not s.sms_enabled:
            return cls(s, approvals)
        if s.sms_provider == "smsgate":
            gw = SmsGate(s.smsgate_url, s.smsgate_user, s.smsgate_password.get_secret_value())
            return cls(s, approvals, gw, gw)
        return cls(s, approvals, SolapiSms(s.solapi_api_key, s.solapi_api_secret.get_secret_value(), s.solapi_sender))

    # ---- 보내기 ----------------------------------------------------------
    async def send(self, text: str) -> dict:
        if not self.sender:
            return {"ok": False, "error": "문자 알림이 설정되지 않았습니다."}
        try:
            await self.sender.send(self.s.notify_phone, text)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            log.warning("문자 발송 실패: %s", e)
            return {"ok": False, "error": str(e)[:300]}

    async def alert(self, text: str) -> dict:
        return await self.send(f"[MS] {text}")

    async def announce(self, c: Created) -> dict:
        """새 제안 알림. 일회용 코드를 함께 보냅니다."""
        p = c.proposal
        test = "[테스트] " if p.is_test else ""
        if self.inbox:
            how = f"승인: '승인 {p.id} {c.code}' 답장\n거절: '거절 {p.id}' 답장"
        else:
            how = f"PC 화면에서 승인/거절 (코드 {c.code})"
        mins = int((p.expires_at - p.created_at) / timedelta(minutes=1))
        return await self.send(f"[MS] {test}주문 승인 요청 #{p.id}\n{p.label}\n사유: {p.reason}\n{how}\n{mins}분 후 만료")

    async def report(self, d: Decision) -> None:
        p = d.proposal
        if p is not None and p.status != "PENDING":
            await self.send(f"[MS] #{p.id} {p.status_label}\n{p.label}\n{(p.result or '')[:60]}")
        elif not d.ok:
            await self.send(f"[MS] {d.message}")

    # ---- 답장 받기 -------------------------------------------------------
    async def handle_sms(self, sender: str, text: str) -> Decision | None:
        """받은 문자 하나를 처리. 내 휴대폰 번호에서 온, 형식에 맞는 답장만 반영합니다."""
        if normalize_phone(sender) != normalize_phone(self.s.notify_phone):
            log.info("등록되지 않은 번호의 문자 무시")
            return None
        r = parse_reply(text)
        if r is None:
            return None
        approve, pid, code = r
        if approve:
            if not code:
                await self.send(f"[MS] 승인하려면 6자리 코드도 함께 보내 주세요. 예: 승인 {pid} 123456")
                return None
            d = await self.approvals.decide(pid, True, code, "code", via="sms")
        elif code:
            d = await self.approvals.decide(pid, False, code, "code", via="sms")
        else:
            # 거절은 주문을 만들지 않으므로 내 번호에서 온 것만 확인하고 코드 없이 받습니다.
            d = await self.approvals.decide(pid, False, None, "local", via="sms")
        await self.report(d)
        return d

    async def poll_once(self) -> int:
        """중계 폰 받은 문자함을 확인. 처음 한 번은 이미 있던 문자를 '본 것'으로만 표시합니다."""
        msgs = await self.inbox.inbox()
        n = 0
        store = self.approvals.store
        for m in sorted(msgs, key=lambda x: (x.received_at is None, x.received_at)):
            if not store.mark_seen(m.id):
                continue
            if not self._baselined:
                continue  # 프로그램을 켜기 전에 와 있던 문자는 처리하지 않음
            await self.handle_sms(m.sender, m.text)
            n += 1
        self._baselined = True
        return n

    async def poll_forever(self, every: float = 5) -> None:
        backoff = every
        while True:
            try:
                await self.poll_once()
                self.last_poll_error = None
                backoff = every
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.last_poll_error = str(e)[:300]
                log.warning("답장 확인 실패: %s", e)
                backoff = min(backoff * 2, 120)
            await asyncio.sleep(backoff)

    async def sweep_forever(self, every: float = 20) -> None:
        while True:
            await asyncio.sleep(every)
            try:
                for p in self.approvals.store.expire_due():
                    await self.send(f"[MS] #{p.id} 만료되어 주문하지 않았습니다.\n{p.label}")
            except Exception:  # noqa: BLE001
                log.exception("만료 처리 실패")

    async def aclose(self) -> None:
        if self.sender:
            await self.sender.aclose()
