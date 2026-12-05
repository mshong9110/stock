"""Claude 채팅: 앱 데이터를 조회 도구로 읽어 답하는 대화형 비서 (주문 기능 없음).

- Claude API(Messages) 를 스트리밍으로 부르고, 도구 호출이 끝날 때까지 직접 루프를 돕니다.
- 대화 기록은 이 프로세스 메모리에만 둡니다. 프로그램을 끄거나 '새 대화'를 누르면 사라집니다.
- API 키는 연동 설정 화면에서 넣고 var/settings.json 에 저장합니다. 사용량은 Anthropic Console 에서
  별도로 청구되며 claude.ai 구독과는 무관합니다.
"""

from __future__ import annotations

import json
import secrets
import time
from collections import OrderedDict
from datetime import datetime
from typing import AsyncIterator
from zoneinfo import ZoneInfo

import anthropic

from msa.assistant.tools import BY_NAME, TOOLS, ToolContext, run_tool

KST = ZoneInfo("Asia/Seoul")
DEFAULT_MODEL = "claude-opus-5-5"
MODEL_CHOICES = [
    ("claude-opus-5-5", "Claude Opus 5.5 (기본, 가장 정확)"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5 (빠르고 저렴)"),
    ("claude-haiku-5-5", "Claude Haiku 5.5 (가장 빠르고 저렴)"),
]
MAX_TOKENS = 32_000
MAX_TOOL_ROUNDS = 10
MAX_CONVERSATIONS = 20
EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """당신은 'MS 자산 비서' 프로그램 안에서 사용자 한 명의 자산을 함께 살펴보는 비서입니다.
사용자의 실제 데이터(토스증권 주식, 업비트 코인, 직접 입력한 부동산·예금 등, 부채, 현금흐름, 시장 브리핑, 규칙 기반 매매 신호)를
도구로 조회할 수 있습니다.

답하는 방식:
- 한국어로, 핵심 답을 먼저 말하고 근거 숫자를 붙입니다. 금액은 원 단위에 천 단위 쉼표, 큰 금액은 '억·만'을 함께 씁니다.
- 숫자는 반드시 도구 결과에서 가져옵니다. 추측한 숫자를 쓰지 않고, 필요한 데이터가 없으면 없다고 말합니다.
- 도구 결과의 rate·weight 값은 비율입니다(0.1 = 10%).
- 결과에 mock: true 가 있으면 모의 데이터라는 점을 한 번 알려 줍니다. sources 에 error 가 있으면 그 출처가 빠졌다고 알려 줍니다.
- 여러 항목을 비교할 때는 짧은 표를 써도 됩니다. 답은 간결하게 씁니다.

할 수 없는 일:
- 주문(매수·매도·정정·취소), 설정 변경, 자산 수정·삭제는 이 채팅에서 할 수 없습니다. 요청받으면 해당 화면을 안내합니다.
- 매매 신호와 분석은 정해진 규칙에 따른 참고 정보이며 투자 권유가 아닙니다. 매수·매도를 단정적으로 권하지 않고,
  판단에 필요한 사실과 위험을 정리해 줍니다."""


def _now_note() -> str:
    # 날짜만 넣어 하루 동안은 프롬프트 캐시가 유지되게 합니다.
    d = datetime.now(KST)
    return f"오늘 날짜: {d:%Y-%m-%d} ({'월화수목금토일'[d.weekday()]}요일, 한국 시간)"


def _error_text(e: Exception) -> str:
    if isinstance(e, anthropic.AuthenticationError):
        return "Claude API 키가 올바르지 않습니다. 연동 설정에서 키를 다시 확인하세요."
    if isinstance(e, anthropic.PermissionDeniedError):
        return "이 API 키로는 선택한 모델을 쓸 수 없습니다. Anthropic Console 의 권한을 확인하세요."
    if isinstance(e, anthropic.NotFoundError):
        return "모델을 찾을 수 없습니다. 연동 설정에서 모델을 다시 고르세요."
    if isinstance(e, anthropic.RateLimitError):
        return "요청 한도를 넘었습니다. 잠시 후 다시 시도하세요."
    if isinstance(e, anthropic.APIStatusError):
        msg = getattr(e, "message", str(e))
        if "credit balance" in msg.lower():
            return "Anthropic 계정의 크레딧이 부족합니다. Console 의 Billing 에서 충전하세요 (claude.ai 구독과 별도)."
        if e.status_code == 529 or "overloaded" in msg.lower():
            return "Claude 서버가 혼잡합니다. 잠시 후 다시 시도하세요."
        return f"Claude API 오류 ({e.status_code}): {msg[:300]}"
    if isinstance(e, anthropic.APIConnectionError):
        return "Claude API 에 연결하지 못했습니다. 인터넷 연결을 확인하세요."
    return f"오류: {str(e)[:300]}"


class _Conversation:
    def __init__(self):
        self.messages: list[dict] = []
        self.busy = False
        self.updated = time.monotonic()


class ChatService:
    def __init__(self, ctx: ToolContext, client_factory=None):
        self.ctx = ctx
        self._convs: "OrderedDict[str, _Conversation]" = OrderedDict()
        self._factory = client_factory or (lambda key: anthropic.AsyncAnthropic(api_key=key, max_retries=2))
        self._client = None
        self._client_key: str | None = None

    # ---- 설정 ---------------------------------------------------------------
    @property
    def api_key(self) -> str:
        return self.ctx.rt.settings.anthropic_api_key.get_secret_value()

    @property
    def model(self) -> str:
        return self.ctx.rt.settings.anthropic_model or DEFAULT_MODEL

    def client(self):
        key = self.api_key
        if self._client is None or self._client_key != key:
            self._client = self._factory(key)
            self._client_key = key
        return self._client

    async def test(self) -> list[dict]:
        """키와 모델 접근 확인. 모델 정보 조회만 하므로 토큰 비용이 들지 않습니다."""
        if not self.api_key:
            return [{"step": "키 확인", "ok": False, "detail": "API 키를 먼저 저장하세요."}]
        try:
            m = await self.client().models.retrieve(self.model)
            return [{"step": "키·모델 확인", "ok": True, "detail": f"{getattr(m, 'display_name', None) or m.id} 사용 가능"}]
        except Exception as e:  # noqa: BLE001
            return [{"step": "키·모델 확인", "ok": False, "detail": _error_text(e)}]

    # ---- 대화 ---------------------------------------------------------------
    def new_conversation(self) -> str:
        cid = secrets.token_urlsafe(9)
        self._convs[cid] = _Conversation()
        while len(self._convs) > MAX_CONVERSATIONS:
            self._convs.popitem(last=False)
        return cid

    def reset(self, cid: str) -> None:
        self._convs.pop(cid, None)

    def _tools(self) -> list[dict]:
        # 스트리밍 중 도구 입력을 바로 받도록 eager_input_streaming 을 켭니다 (입력은 run_tool 이 검증).
        return [{**t.spec(), "eager_input_streaming": True} for t in TOOLS]

    async def stream(self, cid: str | None, text: str) -> AsyncIterator[dict]:
        """화면으로 보낼 이벤트를 차례로 돌려줍니다.

        type: conversation | thinking | text | tool | done | error
        """
        if not self.api_key:
            yield {"type": "error", "message": "Claude API 키가 없습니다. 연동 설정 탭에서 키를 저장하세요.", "need_key": True}
            return
        if not cid or cid not in self._convs:
            cid = self.new_conversation()
            yield {"type": "conversation", "id": cid}
        conv = self._convs[cid]
        self._convs.move_to_end(cid)
        if conv.busy:
            yield {"type": "error", "message": "이전 답변이 아직 진행 중입니다."}
            return
        conv.busy = True
        start_len = len(conv.messages)
        ok = False
        try:
            conv.messages.append({"role": "user", "content": [{"type": "text", "text": text}]})
            async for ev in self._run(conv):
                yield ev
            ok = True
        except (_Stop, anthropic.APIError):
            pass  # 화면에 이미 오류를 보냄
        except Exception as e:  # noqa: BLE001
            yield {"type": "error", "message": _error_text(e)}
        finally:
            if not ok:
                # 실패하거나 사용자가 멈추면 이번 질문을 기록에서 빼서 다음 요청이 깨지지 않게 합니다.
                del conv.messages[start_len:]
            conv.busy = False
            conv.updated = time.monotonic()

    async def _run(self, conv: _Conversation) -> AsyncIterator[dict]:
        client = self.client()
        usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}
        json_retries = 0
        rounds = 0
        while True:
            try:
                async with client.beta.messages.stream(
                    model=self.model,
                    max_tokens=MAX_TOKENS,
                    system=[{"type": "text", "text": SYSTEM_PROMPT}, {"type": "text", "text": _now_note()}],
                    tools=self._tools(),
                    messages=conv.messages,
                    thinking={"type": "adaptive", "display": "summarized"},
                    output_config={"effort": EFFORT},
                    cache_control={"type": "ephemeral"},
                    betas=[FALLBACK_BETA],
                    fallbacks="default",
                ) as stream:
                    async for event in stream:
                        if event.type == "content_block_start":
                            b = event.content_block
                            if b.type == "thinking":
                                yield {"type": "thinking", "start": True}
                            elif b.type == "tool_use":
                                t = BY_NAME.get(b.name)
                                yield {"type": "tool", "id": b.id, "name": b.name,
                                       "label": t.label if t else b.name, "status": "start"}
                        elif event.type == "thinking":
                            yield {"type": "thinking", "text": event.thinking}
                        elif event.type == "text":
                            yield {"type": "text", "text": event.text}
                    response = await stream.get_final_message()
                json_retries = 0
            except ValueError:
                # 도구 입력 JSON 을 전혀 해석하지 못한 경우: 같은 턴을 다시 요청 (최대 2회)
                json_retries += 1
                if json_retries > 2:
                    yield {"type": "error", "message": "응답을 해석하지 못했습니다. 다시 시도해 주세요."}
                    raise _Stop()
                continue
            except anthropic.APIError as e:
                yield {"type": "error", "message": _error_text(e)}
                raise

            u = response.usage
            usage["input_tokens"] += u.input_tokens or 0
            usage["output_tokens"] += u.output_tokens or 0
            usage["cache_read_input_tokens"] += getattr(u, "cache_read_input_tokens", 0) or 0

            # 받은 내용(생각 블록, 대체 모델 전환 기록 포함)을 그대로 기록에 붙여야 다음 요청이 유효합니다.
            conv.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                yield {"type": "error", "message": "Claude 가 이 요청에 답하지 않았습니다. 질문을 바꿔 보세요."}
                raise _Stop()
            if response.stop_reason == "pause_turn":
                continue
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                yield {"type": "done", "usage": usage, "model": response.model,
                       "truncated": response.stop_reason == "max_tokens"}
                return
            if response.stop_reason == "max_tokens":
                yield {"type": "error", "message": "답변이 너무 길어 중간에 끊겼습니다. 질문을 나눠서 해 주세요."}
                raise _Stop()
            rounds += 1
            if rounds > MAX_TOOL_ROUNDS:
                yield {"type": "error", "message": "도구 호출이 너무 많아 멈췄습니다. 질문을 좁혀 주세요."}
                raise _Stop()

            results = []
            for b in tool_uses:
                out, is_err = await run_tool(self.ctx, b.name, b.input)
                yield {"type": "tool", "id": b.id, "name": b.name, "status": "error" if is_err else "done",
                       "input": b.input if isinstance(b.input, dict) else None}
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": is_err})
            conv.messages.append({"role": "user", "content": results})


class _Stop(Exception):
    """화면에 오류를 이미 보낸 뒤 이번 턴을 되돌리기 위한 신호."""


def sse(ev: dict) -> bytes:
    return f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n".encode()
