"""Claude 채팅 탭: 도구 레이어와 스트리밍 도구 호출 루프 (Claude API 는 respx 로 흉내 냄)."""

import json

import anthropic
import httpx2  # anthropic SDK 2.x 의 HTTP 클라이언트 (respx 는 httpx 만 가로챔)
from fastapi.testclient import TestClient

from msa.assistant.tools import BY_NAME, TOOLS, validate_args
from msa.config import Settings
from msa.web.app import create_app

H = {"X-MSA": "1"}
KEY = "sk-ant-api03-testkey-0000000000"
API = "https://api.anthropic.com"


def _sse(events: list[dict]) -> str:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def _msg(mid: str, blocks: list[list[dict]], stop: str) -> str:
    ev = [{"type": "message_start", "message": {"id": mid, "type": "message", "role": "assistant",
                                               "model": "claude-opus-5-5", "content": [], "stop_reason": None,
                                               "stop_sequence": None,
                                               "usage": {"input_tokens": 100, "output_tokens": 1}}}]
    for i, (start, *deltas) in enumerate(blocks):
        ev.append({"type": "content_block_start", "index": i, "content_block": start})
        ev += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        ev.append({"type": "content_block_stop", "index": i})
    ev.append({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
               "usage": {"output_tokens": 20}})
    ev.append({"type": "message_stop"})
    return _sse(ev)


TOOL_TURN = _msg("msg_1", [
    [{"type": "thinking", "thinking": "", "signature": ""},
     {"type": "thinking_delta", "thinking": "포트폴리오를 조회"}, {"type": "signature_delta", "signature": "sig"}],
    [{"type": "tool_use", "id": "toolu_1", "name": "get_portfolio", "input": {}},
     {"type": "input_json_delta", "partial_json": '{"asset_class": "STOCK_US"}'}],
], "tool_use")
TEXT_TURN = _msg("msg_2", [
    [{"type": "text", "text": ""}, {"type": "text_delta", "text": "미국주식 비중은 "},
     {"type": "text_delta", "text": "약 2% 입니다."}],
], "end_turn")


def _events(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


class FakeAPI:
    """Claude API 대신 정해진 응답을 차례로 돌려주고 받은 요청을 기록합니다."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def handler(self, req: httpx2.Request) -> httpx2.Response:
        self.requests.append(req)
        r = self.responses.pop(0)
        if isinstance(r, str):
            return httpx2.Response(200, text=r, headers={"content-type": "text/event-stream"})
        return r

    def body(self, i: int) -> dict:
        return json.loads(self.requests[i].content)

    def factory(self, key: str):
        return anthropic.AsyncAnthropic(api_key=key, base_url=API, max_retries=0,
                                        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler)))


def _app(tmp_path, key=KEY, api: FakeAPI | None = None):
    s = Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True, ANTHROPIC_API_KEY=key)
    return create_app(s, background=False, claude_client_factory=(api or FakeAPI()).factory)


def test_tools_are_read_only_and_schemas_valid():
    names = {t.name for t in TOOLS}
    assert not any(w in n for n in names for w in ("order", "buy", "sell", "delete", "update", "save"))
    for t in TOOLS:
        assert t.input_schema["type"] == "object" and t.input_schema["additionalProperties"] is False
    q = BY_NAME["get_quotes"]
    assert validate_args(q, {}) and validate_args(q, {"symbols": "AAPL"}) and not validate_args(q, {"symbols": ["AAPL"]})
    assert validate_args(BY_NAME["get_portfolio"], {"asset_class": "BOND"})


def test_tools_run_on_mock_data(tmp_path):
    from msa.assistant.tools import run_tool

    app = _app(tmp_path)
    with TestClient(app) as c:
        ctx = app.state.chat.ctx
        for t in TOOLS:
            args = {"symbols": ["005930", "AAPL", "BTC"]} if t.name == "get_quotes" else {}
            out, err = c.portal.call(run_tool, ctx, t.name, args)
            assert not err, (t.name, out)
            assert '"spark"' not in out and '"chart"' not in out
        out, _ = c.portal.call(run_tool, ctx, "get_portfolio", {"asset_class": "CRYPTO"})
        assert {p["asset_class"] for p in json.loads(out)["positions"]} == {"CRYPTO"}
        out, err = c.portal.call(run_tool, ctx, "place_order", {})
        assert err


def test_status_and_settings_key_masked(tmp_path):
    with TestClient(create_app(Settings(MSA_DATA_DIR=tmp_path), background=False)) as c:
        st = c.get("/api/chat/status").json()
        assert st["enabled"] is False and st["model"] == "claude-opus-5-5" and len(st["tools"]) == len(TOOLS)
        assert c.put("/api/settings", json={"anthropic_api_key": "not-a-key"}, headers=H).status_code == 422
        r = c.put("/api/settings", json={"anthropic_api_key": KEY, "anthropic_model": "claude-sonnet-5-5"}, headers=H)
        assert r.status_code == 200 and KEY not in r.text and r.json()["claude_enabled"]
        st = c.get("/api/chat/status").json()
        assert st["enabled"] and st["model"] == "claude-sonnet-5-5"
        assert c.post("/api/chat", json={"message": "hi"}).status_code == 403  # 헤더 없으면 차단


def test_no_key_returns_error_event(tmp_path):
    with TestClient(_app(tmp_path, key="")) as c:
        ev = _events(c.post("/api/chat", json={"message": "안녕"}, headers=H).text)
        assert ev[0]["type"] == "error" and ev[0]["need_key"]


def test_stream_runs_tool_loop_and_keeps_history(tmp_path):
    api = FakeAPI(TOOL_TURN, TEXT_TURN, TEXT_TURN)
    with TestClient(_app(tmp_path, api=api)) as c:
        ev = _events(c.post("/api/chat", json={"message": "미국 비중?"}, headers=H).text)
        types = [e["type"] for e in ev]
        assert types[0] == "conversation" and types[-1] == "done", ev
        assert any(e["type"] == "thinking" and e.get("text") for e in ev)
        tools = [e for e in ev if e["type"] == "tool"]
        assert [t["status"] for t in tools] == ["start", "done"] and tools[0]["label"] == "보유 자산 조회"
        assert "".join(e["text"] for e in ev if e["type"] == "text") == "미국주식 비중은 약 2% 입니다."

        first = api.body(0)
        assert first["model"] == "claude-opus-5-5" and first["fallbacks"] == "default"
        assert first["thinking"]["type"] == "adaptive" and all(t["eager_input_streaming"] for t in first["tools"])
        h = api.requests[0].headers
        assert KEY in (h.get("x-api-key", "") + h.get("authorization", ""))
        second = api.body(1)
        # 두 번째 요청: 생각 블록을 그대로 돌려주고 도구 결과를 붙임
        assert second["messages"][1]["content"][0]["type"] == "thinking"
        res = second["messages"][2]["content"][0]
        assert res["type"] == "tool_result" and res["tool_use_id"] == "toolu_1"
        assert {p["asset_class"] for p in json.loads(res["content"])["positions"]} == {"STOCK_US"}

        # 같은 대화로 이어서 질문하면 이전 기록이 함께 갑니다
        c.post("/api/chat", json={"conversation_id": ev[0]["id"], "message": "고마워"}, headers=H)
        third = api.body(2)
        assert len(third["messages"]) == 5 and third["messages"][4]["content"][0]["text"] == "고마워"


def test_api_error_rolls_back_turn(tmp_path):
    api = FakeAPI(httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "bad"}}),
                  TEXT_TURN)
    with TestClient(_app(tmp_path, api=api)) as c:
        ev = _events(c.post("/api/chat", json={"message": "첫 질문"}, headers=H).text)
        assert ev[-1]["type"] == "error" and "API 키" in ev[-1]["message"]
        ev2 = _events(c.post("/api/chat", json={"conversation_id": ev[0]["id"], "message": "다시"}, headers=H).text)
        assert ev2[-1]["type"] == "done"
        msgs = api.body(1)["messages"]
        assert len(msgs) == 1 and msgs[0]["content"][0]["text"] == "다시"
