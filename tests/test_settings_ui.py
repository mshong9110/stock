import json
import os
import stat

from fastapi.testclient import TestClient

from msa.config import Settings
from msa.settings_store import SettingsStore, SettingsUpdate
from msa.web.app import create_app

H = {"X-MSA": "1"}


def test_store_merge_mask_and_permissions(tmp_path):
    st = SettingsStore(tmp_path / "settings.json")
    st.save(SettingsUpdate(toss_client_id="tsck_live_abc", toss_client_secret="supersecretvalue1234", toss_account_seq="42"))
    if os.name != "nt":  # Windows 는 POSIX 권한 비트가 없음
        assert stat.S_IMODE(os.stat(tmp_path / "settings.json").st_mode) == 0o600
    s = st.merged(Settings(MSA_DATA_DIR=tmp_path))
    assert s.toss_enabled and s.toss_account_seq == 42
    v = st.public_view(s)
    assert "supersecret" not in json.dumps(v) and v["toss_client_secret"]["value"].endswith("1234")
    st.save(SettingsUpdate(toss_client_secret=""))  # 지우기
    assert not st.merged(Settings(MSA_DATA_DIR=tmp_path)).toss_enabled


def test_store_rejects_bad_account(tmp_path):
    st = SettingsStore(tmp_path / "s.json")
    try:
        st.save(SettingsUpdate(toss_account_seq="abc"))
        raise AssertionError
    except ValueError:
        pass


def test_ui_flow_mock_toggle_and_quotes(tmp_path):
    with TestClient(create_app(Settings(MSA_DATA_DIR=tmp_path))) as c:
        st = c.get("/api/status").json()
        assert st["configured"] is False and [s["name"] for s in st["sources"]] == ["manual"]
        assert c.put("/api/settings", json={"mock": True}).status_code == 403  # 헤더 없음
        r = c.put("/api/settings", json={"mock": True}, headers=H).json()
        assert r["mock"] is True
        st = c.get("/api/status").json()
        assert st["configured"] and [s["name"] for s in st["sources"]] == ["toss", "upbit", "manual"]
        q = {x["symbol"]: x for x in c.get("/api/quotes", params={"symbols": "005930, AAPL, BTC"}).json()}
        assert q["005930"]["currency"] == "KRW" and q["AAPL"]["currency"] == "USD" and q["BTC"]["source"] == "업비트 (모의)"
        c.put("/api/settings", json={"mock": False}, headers=H)
        assert [s["name"] for s in c.get("/api/status").json()["sources"]] == ["manual"]


def test_secrets_never_returned_and_tests_need_keys(tmp_path):
    with TestClient(create_app(Settings(MSA_DATA_DIR=tmp_path))) as c:
        steps = c.post("/api/connections/toss/test", headers=H).json()["steps"]
        assert steps[0]["ok"] is False
        r = c.put("/api/settings", json={"upbit_access_key": "AK123", "upbit_secret_key": "SECRET-UPBIT-9999"}, headers=H)
        assert "SECRET-UPBIT" not in r.text and r.json()["upbit_enabled"]
        assert "SECRET-UPBIT" not in c.get("/api/settings").text
        assert [s["name"] for s in c.get("/api/status").json()["sources"]] == ["upbit", "manual"]
        # 실주문은 화면에서 켤 수 없음
        c.put("/api/settings", json={"trading_enabled": True}, headers=H)
        assert c.get("/api/settings").json()["trading_enabled"] is False
