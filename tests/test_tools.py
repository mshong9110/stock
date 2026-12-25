"""조회 도구 레이어 (나중에 MCP 서버가 재사용): 조회 전용이고 모의 데이터에서 동작하는지."""

import json

from fastapi.testclient import TestClient

from msa.assistant.tools import BY_NAME, TOOLS, ToolContext, run_tool, validate_args
from msa.config import Settings
from msa.web.app import create_app


def test_tools_are_read_only_and_schemas_valid():
    names = {t.name for t in TOOLS}
    assert not any(w in n for n in names for w in ("order", "buy", "sell", "delete", "update", "save"))
    for t in TOOLS:
        assert t.input_schema["type"] == "object" and t.input_schema["additionalProperties"] is False
    q = BY_NAME["get_quotes"]
    assert validate_args(q, {}) and validate_args(q, {"symbols": "AAPL"}) and not validate_args(q, {"symbols": ["AAPL"]})
    assert validate_args(BY_NAME["get_portfolio"], {"asset_class": "BOND"})


def test_tools_run_on_mock_data(tmp_path):
    app = create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True), background=False)
    with TestClient(app) as c:
        ctx = ToolContext(app.state.rt, app.state.wealth)
        for t in TOOLS:
            args = {"symbols": ["005930", "AAPL", "BTC"]} if t.name == "get_quotes" else {}
            out, err = c.portal.call(run_tool, ctx, t.name, args)
            assert not err, (t.name, out)
        out, _ = c.portal.call(run_tool, ctx, "get_portfolio", {"asset_class": "CRYPTO"})
        assert {p["asset_class"] for p in json.loads(out)["positions"]} == {"CRYPTO"}
        out, err = c.portal.call(run_tool, ctx, "place_order", {})
        assert err


def test_claude_chat_removed(tmp_path):
    with TestClient(create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True), background=False)) as c:
        assert c.get("/api/chat/status").status_code == 404
        assert c.get("/api/sim/ai").status_code == 404
        assert "anthropic_api_key" not in c.get("/api/settings").json()
